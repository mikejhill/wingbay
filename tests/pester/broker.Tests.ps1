<#
.SYNOPSIS
Pester tests for the broker's pure classes: plan validation, argument building, and environment checks.
#>

[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseDeclaredVarsMoreThanAssignments', '',
    Justification = 'Pester shares variables across BeforeAll, BeforeEach, and It blocks.')]
param()

BeforeAll {
    $repository = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    # Dot-sourcing defines the classes; the broker skips Main when dot-sourced.
    . (Join-Path $repository 'src\wingbay\resources\broker.ps1')
    $script:Json = [BrokerJson]::new()
    $vectorsPath = Join-Path $repository 'tests\fixtures\protocol_vectors.json'
    $script:Vectors = $script:Json.Read([System.IO.File]::ReadAllText($vectorsPath))
}

Describe 'PlanValidator against the shared vectors' {
    BeforeDiscovery {
        $repository = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $vectors = Get-Content -Raw -Path (Join-Path $repository 'tests\fixtures\protocol_vectors.json') | ConvertFrom-Json
        $cases = foreach ($vector in $vectors.entries) { @{ Name = $vector.name; Valid = [bool]$vector.valid } }
    }

    It '<Name> is valid: <Valid>' -ForEach $cases {
        $vector = $script:Vectors['entries'] | Where-Object { $_['name'] -ceq $Name }
        $validator = [PlanValidator]::new([string[]]$script:Vectors['sources'])
        if ($Valid) {
            { $validator.ValidateEntry($vector['entry']) } | Should -Not -Throw
        } else {
            { $validator.ValidateEntry($vector['entry']) } | Should -Throw
        }
    }
}

Describe 'PlanValidator plans' {
    BeforeEach {
        $validator = [PlanValidator]::new([string[]]@('winget'))
        $entry = { param($seq) $script:Json.Read("{""seq"":$seq,""op"":""upgrade"",""id"":""Contoso.Widget"",""source"":""winget""}") }
    }

    It 'accepts a plan of distinct seqs' {
        $plan = [object[]]@((& $entry 1), (& $entry 2))
        $validator.Validate($plan).Count | Should -Be 2
    }

    It 'rejects a repeated seq' {
        { $validator.Validate([object[]]@((& $entry 1), (& $entry 1))) } | Should -Throw '*repeats*'
    }

    It 'rejects an empty plan' {
        { $validator.Validate([object[]]@()) } | Should -Throw '*non-empty*'
    }

    It 'rejects more than the item limit' {
        $plan = [object[]]@(1..([BrokerRules]::MaxItems + 1) | ForEach-Object { & $entry $_ })
        { $validator.Validate($plan) } | Should -Throw '*too many*'
    }

    It 'lowercases an allowlisted source' {
        $raw = $script:Json.Read('{"seq":1,"op":"install","id":"Contoso.Widget","source":"WinGet"}')
        $validator.ValidateEntry($raw).source | Should -BeExactly 'winget'
    }
}

Describe 'ArgumentBuilder' {
    It 'builds the fixed upgrade command line' {
        $entry = @{ seq = 1; op = 'upgrade'; id = 'Contoso.Widget'; source = 'winget'; version = '2.0.1'; scope = 'machine' }
        [ArgumentBuilder]::CommandLine([ArgumentBuilder]::Build($entry)) |
            Should -BeExactly 'upgrade --exact --id Contoso.Widget --version 2.0.1 --source winget --scope machine --silent --disable-interactivity --accept-source-agreements --accept-package-agreements'
    }

    It 'leaves agreement flags out of uninstall' {
        $tokens = [ArgumentBuilder]::Build(@{ seq = 1; op = 'uninstall'; id = 'Contoso.Widget'; source = 'winget' })
        $tokens | Should -Not -Contain '--accept-package-agreements'
        $tokens[0] | Should -BeExactly 'uninstall'
    }

    It 'refuses <Token>' -ForEach @(
        @{ Token = '--override' }
        @{ Token = '--force' }
        @{ Token = '-o' }
        @{ Token = 'a b' }
        @{ Token = 'x"y' }
        @{ Token = '--opt;calc' }
    ) {
        { [ArgumentBuilder]::Assert([string[]]@('upgrade', $Token)) } | Should -Throw
    }
}

Describe 'BrokerJson' {
    It 'refuses a line over the limit' {
        { $script:Json.Read(' ' * ([BrokerRules]::MaxLineChars + 1)) } | Should -Throw '*line limit*'
    }

    It 'refuses text that is not JSON' {
        { $script:Json.Read('{not json') } | Should -Throw '*not JSON*'
    }

    It 'writes one compact line' {
        $script:Json.Write([ordered]@{ type = 'run'; seq = 7 }) | Should -BeExactly '{"type":"run","seq":7}'
    }
}

Describe 'EnvironmentGuard' {
    It 'reads configured source names' {
        $exported = "{""Name"":""winget"",""Type"":""Microsoft.PreIndexed.Package""}`r`n{""Name"":""Contoso-Feed""}`r`n"
        [EnvironmentGuard]::Sources($script:Json, $exported) | Should -Be @('winget', 'contoso-feed')
    }

    It 'keeps only allowlisted sources that are configured' {
        [EnvironmentGuard]::Allowed([string[]]@('winget', 'msstore'), [string[]]@('winget')) | Should -Be @('winget')
    }
}

Describe 'BrokerRules' {
    It 'keeps restart codes in sync with the Python side' {
        [BrokerRules]::RebootCodes | Should -Contain -1978334967
        [BrokerRules]::RebootCodes | Should -Not -Contain -1978334966
    }
}

Describe 'BrokerSession output streaming' {
    BeforeEach {
        $session = [BrokerSession]::new($false)
        $script:Sent = [System.IO.MemoryStream]::new()
        $session._Writer = [System.IO.StreamWriter]::new($script:Sent, [System.Text.UTF8Encoding]::new($false))
        $session._Writer.NewLine = "`n"
        $session._Writer.AutoFlush = $true
        # chcp.com takes no arguments, prints one line, and exits 0: a harmless stand-in for winget.
        $session._Winget.Path = [System.IO.Path]::Combine([System.Environment]::SystemDirectory, 'chcp.com')
        $messages = {
            [System.Text.Encoding]::UTF8.GetString($script:Sent.ToArray()).Split("`n") |
                Where-Object { $_ } | ForEach-Object { $script:Json.Read($_) }
        }
    }

    It 'relays the console bytes as base64 output messages and returns the exit code' {
        $session._Stream(7, [string[]]@()) | Should -Be 0
        $sent = @(& $messages)
        $sent.Count | Should -BeGreaterThan 0
        foreach ($message in $sent) {
            $message['type'] | Should -BeIn @('output', 'progress')
            $message['seq'] | Should -Be 7
        }
        $output = @($sent | Where-Object { $_['type'] -eq 'output' })
        $bytes = [System.Convert]::FromBase64String($output[0]['data'])
        $bytes.Length | Should -BeGreaterThan 0
        $bytes.Length | Should -BeLessOrEqual ([BrokerRules]::ChunkBytes)
        @($output[0].Keys) | Sort-Object | Should -Be @('data', 'seq', 'type')
    }
}

Describe 'BrokerSession when the parent closes the pipe' {
    BeforeEach {
        $session = [BrokerSession]::new($false)
        $name = "wingbay-test-$([guid]::NewGuid())"
        $server = [System.IO.Pipes.NamedPipeServerStream]::new($name, 'In', 1, 'Byte', 'Asynchronous')
        $script:Client = [System.IO.Pipes.NamedPipeClientStream]::new('.', $name, 'Out')
        $connected = $server.WaitForConnectionAsync()
        $script:Client.Connect(5000)
        $connected.Wait()
        $session._Writer = [System.IO.StreamWriter]::new($script:Client, [System.Text.UTF8Encoding]::new($false))
        $session._Writer.AutoFlush = $true
        $server.Dispose()
        # waitfor.exe waits for a signal nobody sends and changes nothing.
        $info = [System.Diagnostics.ProcessStartInfo]::new(
            [System.IO.Path]::Combine([System.Environment]::SystemDirectory, 'waitfor.exe'), "Wingbay$PID")
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        $script:Waiting = [System.Diagnostics.Process]::Start($info)
    }

    AfterEach {
        if (-not $script:Waiting.HasExited) { $script:Waiting.Kill() }
        $script:Client.Dispose()
    }

    It 'fails to relay with an IOException, which makes the broker end winget' {
        $caught = $null
        try { $null = $session._Relay(7, $script:Waiting) } catch [System.IO.IOException] { $caught = $_ }
        $caught | Should -Not -BeNullOrEmpty
        [BrokerSession]::_End($script:Waiting) | Should -BeTrue
        $script:Waiting.HasExited | Should -BeTrue
    }

    It 'reports a winget that had already exited as not ended' {
        $script:Waiting.Kill()
        $script:Waiting.WaitForExit()
        [BrokerSession]::_End($script:Waiting) | Should -BeFalse
    }
}

Describe 'BrokerSession waiting for the parent' {
    BeforeAll {
        # A clock that jumps ten minutes on each reading; after three, the parent "exits".
        class StepClock {
            [int]$Reads = 0
            [System.DateTime]$Time = [System.DateTime]::UtcNow
            [object]$Guard

            StepClock([object]$guard) {
                $this.Guard = $guard
            }

            [System.DateTime] Now() {
                $this.Reads++
                if ($this.Reads -gt 3) { $this.Guard.Parent = $null }
                $this.Time = $this.Time.AddMinutes(10)
                return $this.Time
            }
        }
    }

    BeforeEach {
        $session = [BrokerSession]::new($false)
        # An asynchronous pipe nobody writes to: the read never completes.
        $name = "wingbay-test-$([guid]::NewGuid())"
        $script:Server = [System.IO.Pipes.NamedPipeServerStream]::new($name, 'Out', 1, 'Byte', 'Asynchronous')
        $client = [System.IO.Pipes.NamedPipeClientStream]::new('.', $name, 'In', 'Asynchronous')
        $connected = $script:Server.WaitForConnectionAsync()
        $client.Connect(5000)
        $connected.Wait()
        $session._Reader = [System.IO.StreamReader]::new($client)
        $session._Guard.Parent = [System.Diagnostics.Process]::GetCurrentProcess()
        $session._Clock = [StepClock]::new($session._Guard)
    }

    AfterEach {
        $session._Reader.Dispose()
        $script:Server.Dispose()
    }

    It 'refuses a plan that does not arrive in time' {
        { $session._ReadLine([BrokerRules]::PlanSeconds) } | Should -Throw '*idle timeout*'
    }

    It 'waits for the next run request without a limit until the parent exits' {
        # A parent that has already exited; the wait ends on its first check.
        $info = [System.Diagnostics.ProcessStartInfo]::new($env:ComSpec, '/c exit')
        $info.CreateNoWindow = $true
        $info.UseShellExecute = $false
        $parent = [System.Diagnostics.Process]::Start($info)
        $parent.WaitForExit()
        $session._Guard.Parent = $parent
        { $session._ReadLine(0) } | Should -Throw '*parent exited*'
        $session._Clock.Reads | Should -Be 0 -Because 'no limit means the clock is never read'
    }
}
