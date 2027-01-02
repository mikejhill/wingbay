<#
.SYNOPSIS
Wingbay catalog bridge: answers JSON-lines requests on stdin with the WinGet COM API.

.DESCRIPTION
Runs unelevated in Windows PowerShell 5.1 for the life of a Wingbay session.
It imports Microsoft.WinGet.Client, reads installed and available packages,
reads installer elevation facts through the internal COM objects the module
wraps, and runs user-route installs, upgrades, and uninstalls through the
module's cmdlets, which return structured results.

Each request is one JSON object per line on stdin:
    {"id": 1, "op": "hello"}
Each response is one JSON object per line on stdout:
    {"id": 1, "ok": true, "result": {...}}  or  {"id": 1, "ok": false, "error": "..."}
Lines with an "event" key report progress for the request with the same id.
Diagnostics go to stderr.

.PARAMETER ModulePath
Path of Microsoft.WinGet.Client.psd1. When omitted, the newest version found
under the PowerShell 7 and Windows PowerShell module roots is used.

.EXAMPLE
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File bridge.ps1
Started by Wingbay; type {"id":1,"op":"hello"} to try it by hand.

.NOTES
Windows PowerShell 5.1 is required: the module's COM activation does not
work in PowerShell 7 here. See docs/decisions for the exception record.
#>
[CmdletBinding()]
param(
    [string]$ModulePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

#region Constants
$BridgeProtocol = 2
$ModuleName = 'Microsoft.WinGet.Client'
$SearchLimit = 100
# Sources of this type answer over the network; a search asks them separately.
$RestSourceType = 'Microsoft.Rest'
$MetadataTypeName = 'Microsoft.Management.Deployment.PackageVersionMetadataField'
$FactoryTypeName = 'Microsoft.WinGet.Client.Engine.Helpers.ManagementDeploymentFactory'
#endregion Constants

#region Functions
<#
.SYNOPSIS
Return the module manifest to import: the given path or the newest one installed.
#>
function Find-WinGetModule {
    [CmdletBinding()]
    [OutputType([string])]
    param(
        [string]$Path
    )
    if ($Path) {
        if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
            throw "Process: Find module. Error: '$Path' does not exist. Solution: Fix bridge.modulePath in the config file."
        }
        return $Path
    }
    $documents = [Environment]::GetFolderPath('MyDocuments')
    $programFiles = [Environment]::GetFolderPath('ProgramFiles')
    $roots = @(
        (Join-Path $documents 'PowerShell\Modules'),
        (Join-Path $documents 'WindowsPowerShell\Modules'),
        (Join-Path $programFiles 'PowerShell\Modules'),
        (Join-Path $programFiles 'WindowsPowerShell\Modules')
    )
    $candidates = foreach ($root in $roots) {
        $folder = Join-Path $root $ModuleName
        if (Test-Path -LiteralPath $folder -PathType Container) {
            foreach ($version in Get-ChildItem -LiteralPath $folder -Directory) {
                $manifest = Join-Path $version.FullName "$ModuleName.psd1"
                $parsed = $null
                if ((Test-Path -LiteralPath $manifest) -and [version]::TryParse($version.Name, [ref]$parsed)) {
                    [pscustomobject]@{ Version = $parsed; Path = $manifest }
                }
            }
        }
    }
    $best = $candidates | Sort-Object -Property Version -Descending | Select-Object -First 1
    if ($null -eq $best) {
        throw "Process: Find module. Error: $ModuleName is not installed. Solution: Run 'Install-Module $ModuleName -Scope CurrentUser'."
    }
    return $best.Path
}

<#
.SYNOPSIS
Write one JSON line to stdout.
#>
function Write-BridgeLine {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)]
        [System.Collections.IDictionary]$Message
    )
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject $Message -Depth 6 -Compress))
    [Console]::Out.Flush()
}

<#
.SYNOPSIS
Return the value of a string property, or $null.
#>
function ConvertTo-BridgeText {
    [CmdletBinding()]
    [OutputType([string])]
    param(
        [AllowNull()]
        [object]$Value
    )
    if ($null -eq $Value) { return $null }
    $text = "$Value"
    if ($text.Length -eq 0) { return $null }
    return $text
}
<#
.SYNOPSIS
Return the installer scopes to try, in order, as WinGet itself would select.

.DESCRIPTION
An upgrade keeps the installed scope but accepts an installer whose manifest
declares no scope ('<Scope>OrUnknown'), exactly as WinGet's own upgrade does.
It never falls back to the other scope: WinGet would refuse that upgrade, so
classifying it as runnable would only defer the failure to the run.
Installs and packages with an unknown installed scope accept any scope.
#>
function Get-InstallerScopeOrder {
    [CmdletBinding()]
    [OutputType([string[]])]
    param(
        [Parameter(Mandatory)]
        [string]$Action,
        [AllowNull()]
        [string]$InstalledScope
    )
    if ($Action -eq 'upgrade' -and $InstalledScope -in 'User', 'System') {
        return [string[]]@($InstalledScope, "$($InstalledScope)OrUnknown")
    }
    return [string[]]@('Any')
}

#endregion Functions

#region Classes
<#
.SYNOPSIS
The WinGet session: module objects, internal COM accessors, and caches.
#>
class WinGetSession {
    [string]$ModuleVersion
    hidden [object]$_Factory
    hidden [System.Reflection.PropertyInfo]$_ComProperty
    hidden [type]$_Field
    hidden [System.Reflection.FieldInfo]$_ReleaseField
    hidden [hashtable]$_Installed = @{}
    hidden [hashtable]$_Found = @{}

    <#
    .SYNOPSIS
    Import the module and resolve the internal types the bridge depends on.
    #>
    WinGetSession([string]$manifest) {
        $module = Import-Module -Name $manifest -PassThru -Force
        $this.ModuleVersion = "$($module.Version)"
        $null = Get-WinGetSource
        $engine = [AppDomain]::CurrentDomain.GetAssemblies() |
            Where-Object { $_.GetName().Name -eq 'Microsoft.WinGet.Client.Engine' } |
            Select-Object -First 1
        if ($null -eq $engine) { throw 'contract: the module engine assembly did not load' }
        $factoryType = $engine.GetType($script:FactoryTypeName)
        if ($null -eq $factoryType) { throw "contract: $($script:FactoryTypeName) is missing" }
        $this._Factory = $factoryType.GetProperty('Instance').GetValue($null)
    }

    <#
    .SYNOPSIS
    Return the COM catalog package behind a module wrapper object.
    #>
    [object] Com([object]$wrapper) {
        if ($null -eq $this._ComProperty) {
            $flags = [Reflection.BindingFlags]'Instance, Public, NonPublic'
            $this._ComProperty = $wrapper.GetType().GetProperty('CatalogPackageCOM', $flags)
            if ($null -eq $this._ComProperty) { throw 'contract: CatalogPackageCOM is missing' }
        }
        return $this._ComProperty.GetValue($wrapper)
    }

    <#
    .SYNOPSIS
    Read one installed-version metadata field ('InstalledScope' or 'InstallerType').
    #>
    [string] Metadata([object]$version, [string]$field) {
        if ($null -eq $version) { return $null }
        if ($null -eq $this._Field) {
            $this._Field = $version.GetType().Assembly.GetType($script:MetadataTypeName)
            if ($null -eq $this._Field) { throw "contract: $($script:MetadataTypeName) is missing" }
        }
        return ConvertTo-BridgeText $version.GetMetadata([Enum]::Parse($this._Field, $field))
    }

    <#
    .SYNOPSIS
    Return the name of the catalog a package's available version comes from.
    #>
    [string] SourceOf([object]$com) {
        try {
            $available = $com.DefaultInstallVersion
            if ($null -eq $available) { return $null }
            return ConvertTo-BridgeText $available.PackageCatalog.Info.Name
        } catch {
            return $null
        }
    }

    <#
    .SYNOPSIS
    Return the newest catalog version when it is newer than the installed one,
    even where WinGet hides the update because the package is pinned.
    #>
    [string] NewerOf([object]$com) {
        try {
            $default = $com.DefaultInstallVersion
            if ($null -eq $default -or $null -eq $com.InstalledVersion) { return $null }
            if ([string]$com.InstalledVersion.CompareToVersion($default.Version) -ne 'Lesser') { return $null }
            return ConvertTo-BridgeText $default.Version
        } catch {
            return $null
        }
    }

    <#
    .SYNOPSIS
    Read every installed package. COM properties are read directly: the module
    wrapper properties are uncached COM round trips.
    #>
    [object[]] Installed() {
        $this._Installed = @{}
        [GC]::Collect()
        $rows = [System.Collections.Generic.List[object]]::new()
        foreach ($wrapper in @(Get-WinGetPackage)) {
            $com = $this.Com($wrapper)
            $update = [bool]$com.IsUpdateAvailable
            $this._Installed[[string]$com.Id] = $wrapper
            $rows.Add([ordered]@{
                    id        = [string]$com.Id
                    name      = [string]$com.Name
                    installed = ConvertTo-BridgeText $com.InstalledVersion.Version
                    available = $(if ($update) { ConvertTo-BridgeText $com.DefaultInstallVersion.Version } else { $null })
                    # IsUpdateAvailable is false for pinned packages; this keeps their update visible.
                    newer     = $(if ($update) { $null } else { $this.NewerOf($com) })
                    source    = $this.SourceOf($com)
                })
        }
        return $rows.ToArray()
    }

    <#
    .SYNOPSIS
    Read the installed versions of the package with exactly this id, afresh.
    #>
    [object[]] InstalledVersions([string]$id) {
        $rows = [System.Collections.Generic.List[object]]::new()
        foreach ($wrapper in @(Get-WinGetPackage -Id $id -MatchOption EqualsCaseInsensitive)) {
            $com = $this.Com($wrapper)
            if ($null -eq $com.InstalledVersion) { continue }
            $rows.Add([ordered]@{ version = ConvertTo-BridgeText $com.InstalledVersion.Version })
        }
        return $rows.ToArray()
    }

    <#
    .SYNOPSIS
    Search the configured catalogs.

    .DESCRIPTION
    Each source is searched on its own, so a row's source is the one asked
    and nothing reads DefaultInstallVersion: that reads each package's
    manifest (a REST call for msstore) and made a search take seconds. The
    versions request fills versions in afterwards. Pre-indexed sources
    (winget) answer in about 0.1 s; REST sources (msstore) take over a
    second, so they are a separate request ($remote) that the caller makes
    after showing the fast results. A local search starts a new result set;
    a remote one adds to it.
    #>
    [object[]] Search([string]$query, [bool]$remote) {
        if (-not $remote) { $this._Found = @{} }
        $rows = [System.Collections.Generic.List[object]]::new()
        foreach ($source in @(Get-WinGetSource)) {
            if (([string]$source.Type -eq $script:RestSourceType) -ne $remote) { continue }
            $name = [string]$source.Name
            foreach ($wrapper in @(Find-WinGetPackage -Query $query -Source $name -Count $script:SearchLimit)) {
                $com = $this.Com($wrapper)
                $id = [string]$com.Id
                if ($this._Found.ContainsKey($id)) { continue }
                $this._Found[$id] = $wrapper
                $rows.Add([ordered]@{
                        id        = $id
                        name      = [string]$com.Name
                        installed = $null
                        available = $null
                        source    = ConvertTo-BridgeText $name
                    })
            }
        }
        return $rows.ToArray()
    }

    <#
    .SYNOPSIS
    Return the package a list or search read, or $null.
    #>
    [object] Known([string]$id) {
        $wrapper = $this.Wrapper($id)
        if ($null -eq $wrapper) { return $null }
        return $this.Com($wrapper)
    }

    <#
    .SYNOPSIS
    Return the module object of a package a list or search read, or $null.
    #>
    [object] Wrapper([string]$id) {
        if ($this._Found.ContainsKey($id)) { return $this._Found[$id] }
        if ($this._Installed.ContainsKey($id)) { return $this._Installed[$id] }
        return $null
    }

    <#
    .SYNOPSIS
    Return the COM object of one offered version, or $null.

    .DESCRIPTION
    Windows PowerShell cannot enumerate the COM list of versions, so the
    module's own object finds the version.
    #>
    [object] Release([object]$wrapper, [string]$version) {
        if (@($wrapper.AvailableVersions) -cnotcontains $version) { return $null }
        $info = $wrapper.GetPackageVersionInfo($version)
        if ($null -eq $this._ReleaseField) {
            $flags = [Reflection.BindingFlags]'Instance, NonPublic'
            $this._ReleaseField = $info.GetType().GetField('packageVersionInfo', $flags)
            if ($null -eq $this._ReleaseField) { throw 'contract: packageVersionInfo is missing' }
        }
        return $this._ReleaseField.GetValue($info)
    }

    <#
    .SYNOPSIS
    Return the version an install would get for packages the last list or search read.
    #>
    [object[]] Versions([string[]]$ids) {
        $rows = [System.Collections.Generic.List[object]]::new()
        foreach ($id in $ids) {
            $com = $this.Known($id)
            if ($null -eq $com -or $null -eq $com.DefaultInstallVersion) { continue }
            $rows.Add([ordered]@{
                    id      = [string]$com.Id
                    version = ConvertTo-BridgeText $com.DefaultInstallVersion.Version
                })
        }
        return $rows.ToArray()
    }

    <#
    .SYNOPSIS
    Return what a package is, from its catalog manifest.
    #>
    [System.Collections.IDictionary] Details([string]$id) {
        $row = [ordered]@{ description = $null; publisher = $null; homepage = $null; license = $null; licenseUrl = $null }
        $com = $this.Known($id)
        if ($null -eq $com -or $null -eq $com.DefaultInstallVersion) { return $row }
        $metadata = $com.DefaultInstallVersion.GetCatalogPackageMetadata()
        if ($null -eq $metadata) { return $row }
        $description = ConvertTo-BridgeText $metadata.ShortDescription
        if (-not $description) { $description = ConvertTo-BridgeText $metadata.Description }
        $row.description = $description
        $row.publisher = ConvertTo-BridgeText $metadata.Publisher
        $row.homepage = ConvertTo-BridgeText $metadata.PackageUrl
        $row.license = ConvertTo-BridgeText $metadata.License
        $row.licenseUrl = ConvertTo-BridgeText $metadata.LicenseUrl
        return $row
    }

    <#
    .SYNOPSIS
    Return every version of a package the sources offer, in no fixed order.
    #>
    [object[]] Releases([string]$id) {
        $rows = [System.Collections.Generic.List[object]]::new()
        $wrapper = $this.Wrapper($id)
        if ($null -eq $wrapper) { return $rows.ToArray() }
        foreach ($version in @($wrapper.AvailableVersions)) {
            $rows.Add([ordered]@{ version = ConvertTo-BridgeText $version })
        }
        return $rows.ToArray()
    }

    <#
    .SYNOPSIS
    Return the release notes of one version of a package, from its manifest.

    .DESCRIPTION
    Without a version, or with the version an install would get, this reads the
    manifest the details request already fetched.
    #>
    [System.Collections.IDictionary] ReleaseNotes([string]$id, [string]$version) {
        $row = [ordered]@{ version = ConvertTo-BridgeText $version; notes = $null; url = $null }
        $com = $this.Known($id)
        if ($null -eq $com) { return $row }
        $release = $com.DefaultInstallVersion
        if ($version -and ($null -eq $release -or [string]$release.Version -ne $version)) {
            $release = $this.Release($this.Wrapper($id), $version)
        }
        if ($null -eq $release) { return $row }
        $row.version = ConvertTo-BridgeText $release.Version
        $metadata = $release.GetCatalogPackageMetadata()
        if ($null -eq $metadata) { return $row }
        $row.notes = ConvertTo-BridgeText $metadata.ReleaseNotes
        $row.url = ConvertTo-BridgeText $metadata.ReleaseNotesUrl
        return $row
    }

    <#
    .SYNOPSIS
    Return elevation facts for packages read by the last list or search.

    .DESCRIPTION
    An install of a package no search found, such as a dependency (ADR-0022),
    is looked up by its exact id in the pre-indexed sources first.
    #>
    [object[]] Facts([string]$action, [string[]]$ids) {
        $rows = [System.Collections.Generic.List[object]]::new()
        $cache = if ($action -eq 'install') { $this._Found } else { $this._Installed }
        foreach ($id in $ids) {
            if ($action -eq 'install' -and -not $cache.ContainsKey($id)) { $this.FindExact($id) }
            if (-not $cache.ContainsKey($id)) { continue }
            $rows.Add($this.FactsOf($action, $this.Com($cache[$id])))
        }
        return $rows.ToArray()
    }

    <#
    .SYNOPSIS
    Add the package with exactly this id to the search results, if a
    pre-indexed source has it.
    #>
    [void] FindExact([string]$id) {
        foreach ($source in @(Get-WinGetSource)) {
            if ([string]$source.Type -eq $script:RestSourceType) { continue }
            $found = @(Find-WinGetPackage -Id $id -MatchOption Equals -Source ([string]$source.Name))
            foreach ($wrapper in $found) {
                if ([string]$this.Com($wrapper).Id -eq $id) {
                    $this._Found[$id] = $wrapper
                    return
                }
            }
        }
    }

    <#
    .SYNOPSIS
    Return the facts for one COM package.
    #>
    [System.Collections.IDictionary] FactsOf([string]$action, [object]$com) {
        $installedScope = $this.Metadata($com.InstalledVersion, 'InstalledScope')
        $row = [ordered]@{
            id             = [string]$com.Id
            source         = $this.SourceOf($com)
            installedScope = $installedScope
            installedType  = $this.Metadata($com.InstalledVersion, 'InstallerType')
            elevation      = $null
            scope          = $null
            installerType  = $null
            nestedType     = $null
            applicable     = $null
        }
        if ($action -eq 'uninstall' -or $null -eq $com.DefaultInstallVersion) { return $row }
        $installer = $this.ApplicableInstaller($action, $com, $installedScope, $row.installedType)
        $row.applicable = $null -ne $installer
        if ($null -ne $installer) {
            $row.elevation = ConvertTo-BridgeText $installer.ElevationRequirement
            $row.scope = ConvertTo-BridgeText $installer.Scope
            $row.installerType = ConvertTo-BridgeText $installer.InstallerType
            $row.nestedType = ConvertTo-BridgeText $installer.NestedInstallerType
        }
        return $row
    }

    <#
    .SYNOPSIS
    Return the installer WinGet would pick, preferring the installed scope and type.

    .DESCRIPTION
    Upgrades keep the installed scope (see Get-InstallerScopeOrder) and prefer
    the installed installer type, dropping the type preference if nothing
    matches. Returns $null when WinGet would find no applicable installer.
    #>
    [object] ApplicableInstaller([string]$action, [object]$com, [string]$installedScope, [string]$installedType) {
        $typeEnum = $null
        $scopes = Get-InstallerScopeOrder -Action $action -InstalledScope $installedScope
        $types = @($null)
        if ($installedType) {
            $probe = $this._Factory.CreateInstallOptions()
            $typeEnum = $probe.InstallerType.GetType()
            $parsed = $null
            if ([Enum]::GetNames($typeEnum) -contains $installedType) {
                $parsed = [Enum]::Parse($typeEnum, $installedType, $true)
                $types = @($parsed, $null)
            }
        }
        foreach ($type in $types) {
            foreach ($scope in $scopes) {
                $options = $this._Factory.CreateInstallOptions()
                $options.PackageInstallScope = $scope
                if ($null -ne $type) { $options.InstallerType = $type }
                $installer = $com.DefaultInstallVersion.GetApplicableInstaller($options)
                if ($null -ne $installer) { return $installer }
            }
        }
        return $null
    }
}
#endregion Classes

#region Main
<#
.SYNOPSIS
Serve requests until stdin closes or a quit request arrives.
#>
function Invoke-Bridge {
    [CmdletBinding()]
    param(
        [string]$Path
    )
    $utf8 = [System.Text.UTF8Encoding]::new($false)
    [Console]::OutputEncoding = $utf8
    [Console]::InputEncoding = $utf8
    $session = $null
    $startError = $null
    try {
        $session = [WinGetSession]::new((Find-WinGetModule -Path $Path))
    } catch {
        $startError = $_.Exception.Message
    }
    while ($null -ne ($line = [Console]::In.ReadLine())) {
        $id = $null
        try {
            # A writer that starts with a byte order mark must not break the first request.
            $request = ConvertFrom-Json -InputObject $line.TrimStart([char]0xFEFF)
            $id = $request.id
            $op = [string]$request.op
            if ($op -eq 'quit') {
                Write-BridgeLine @{ id = $id; ok = $true; result = $null }
                return
            }
            if ($op -eq 'hello') {
                $result = [ordered]@{
                    protocol = $script:BridgeProtocol
                    ps       = "$($PSVersionTable.PSVersion)"
                    module   = $(if ($null -ne $session) { $session.ModuleVersion } else { $null })
                    error    = $startError
                }
            } elseif ($null -eq $session) {
                throw $startError
            } elseif ($op -eq 'list') {
                $result = $session.Installed()
            } elseif ($op -eq 'installed') {
                $result = $session.InstalledVersions([string]$request.packageId)
            } elseif ($op -eq 'search') {
                $result = $session.Search([string]$request.query, [bool]$request.remote)
            } elseif ($op -eq 'versions') {
                $result = $session.Versions([string[]]@($request.ids))
            } elseif ($op -eq 'details') {
                $result = $session.Details([string]$request.packageId)
            } elseif ($op -eq 'releases') {
                $result = $session.Releases([string]$request.packageId)
            } elseif ($op -eq 'releaseNotes') {
                $result = $session.ReleaseNotes([string]$request.packageId, [string]$request.version)
            } elseif ($op -eq 'facts') {
                $result = $session.Facts([string]$request.action, [string[]]@($request.ids))
            } else {
                throw "unknown op '$op'"
            }
            Write-BridgeLine @{ id = $id; ok = $true; result = $result }
        } catch {
            Write-BridgeLine @{ id = $id; ok = $false; error = $_.Exception.Message }
        }
    }
}

# Dot-sourcing (the Pester tests) defines the functions without starting the loop.
if ($MyInvocation.InvocationName -ne '.') {
    Invoke-Bridge -Path $ModulePath
}
#endregion Main
