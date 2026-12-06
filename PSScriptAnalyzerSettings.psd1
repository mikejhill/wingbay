@{
    Severity     = @('Error', 'Warning')
    ExcludeRules = @(
        # The broker and bridge talk JSON lines over stdout; Write-Host is never used,
        # but [Console]::Out is deliberate, so the output-stream rules do not apply.
        'PSAvoidUsingWriteHost'
    )
}
