<#
.SYNOPSIS
    Per-user (HKCU) fix for AutoCAD 2020 Simplified Chinese empty LCID=0 TypeLib entries.
    Does not touch HKLM and requires no administrator privileges.

.EXAMPLE
    .\tools\fix_autocad2020_typelib_hkcu.ps1
    .\tools\fix_autocad2020_typelib_hkcu.ps1 -Rollback
#>
param(
    [switch]$Rollback
)

$ErrorActionPreference = 'Stop'

$entries = @(
    @{
        Guid = '{E2077CF2-3573-4E66-B1DC-01118675056D}'
        Tlb  = 'C:\Program Files\Common Files\Autodesk Shared\acax23chs.tlb'
    },
    @{
        Guid = '{C5661B4E-34DA-4F36-8D82-AB2BFBF4B1F1}'
        Tlb  = 'C:\Program Files\Common Files\Autodesk Shared\axdb23chs.tlb'
    }
)

if ($Rollback) {
    foreach ($e in $entries) {
        $base = "HKCU:\Software\Classes\TypeLib\$($e.Guid)"
        if (Test-Path $base) {
            Remove-Item -Path $base -Recurse -Force
            Write-Host "Removed: $base"
        } else {
            Write-Host "Not present: $base"
        }
    }
    exit 0
}

foreach ($e in $entries) {
    if (-not (Test-Path $e.Tlb)) {
        throw "Expected TLB file not found: $($e.Tlb)"
    }
    foreach ($sub in @('1.0\0\win32', '1.0\0\win64', '1.0\409\win32', '1.0\409\win64')) {
        $key = "HKCU:\Software\Classes\TypeLib\$($e.Guid)\$sub"
        New-Item -Path $key -Force | Out-Null
        Set-ItemProperty -Path $key -Name '(default)' -Value $e.Tlb
        Write-Host "Set: $key => $($e.Tlb)"
    }
}
