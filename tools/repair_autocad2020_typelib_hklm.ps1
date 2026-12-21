<#
.SYNOPSIS
    Back up AutoCAD 2020 TypeLib HKLM keys, clean empty stub language subkeys,
    and register acax23chs.tlb & axdb23chs.tlb via Windows oleaut32 LoadTypeLibEx(REGKIND_REGISTER).
    Must be run from an Administrator PowerShell with all AutoCAD processes closed.
#>
$ErrorActionPreference = 'Stop'

# Verify Administrator
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    throw 'Please run this script from an Administrator PowerShell.'
}

$backupDir = Join-Path $PSScriptRoot '..\_tmp\reg_backup'
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'

$guids = @(
    '{E2077CF2-3573-4E66-B1DC-01118675056D}',
    '{C5661B4E-34DA-4F36-8D82-AB2BFBF4B1F1}'
)

# 1. Full backup before any change
foreach ($g in $guids) {
    $out = Join-Path $backupDir "typelib_${g}_${stamp}.reg"
    reg export "HKLM\SOFTWARE\Classes\TypeLib\$g" $out /y | Out-Null
    Write-Host "Backed up: $out"
}

# 2. Remove empty language stub keys (e.g. 0\win32 = "") that short-circuit TypeLib lookup
foreach ($g in $guids) {
    $verKey = "HKLM:\SOFTWARE\Classes\TypeLib\$g\1.0"
    if (Test-Path $verKey) {
        Get-ChildItem $verKey | ForEach-Object {
            $name = $_.PSChildName
            if ($name -in @('FLAGS', 'HELPDIR')) { return }
            $w32 = Join-Path $_.PSPath 'win32'
            $w64 = Join-Path $_.PSPath 'win64'
            $v32 = if (Test-Path $w32) { (Get-ItemProperty $w32 -ErrorAction SilentlyContinue).'(default)' } else { $null }
            $v64 = if (Test-Path $w64) { (Get-ItemProperty $w64 -ErrorAction SilentlyContinue).'(default)' } else { $null }
            if ([string]::IsNullOrWhiteSpace($v32) -and [string]::IsNullOrWhiteSpace($v64)) {
                Remove-Item $_.PSPath -Recurse -Force
                Write-Host "Removed empty language stub: $g\1.0\$name"
            }
        }
    }
}

# 3. Officially register the 64-bit TLB files via oleaut32!LoadTypeLibEx(..., REGKIND_REGISTER=1)
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class TlbReg {
    [DllImport("oleaut32.dll", CharSet = CharSet.Unicode)]
    public static extern int LoadTypeLibEx(string szFile, int regkind, out IntPtr pptlib);
    public static int Register(string path) {
        IntPtr p = IntPtr.Zero;
        int hr = LoadTypeLibEx(path, 1, out p); // REGKIND_REGISTER = 1
        if (p != IntPtr.Zero) Marshal.Release(p);
        return hr;
    }
}
"@

$tlbs = @(
    'C:\Program Files\Common Files\Autodesk Shared\axdb23chs.tlb',
    'C:\Program Files\Common Files\Autodesk Shared\acax23chs.tlb'
)
foreach ($tlb in $tlbs) {
    if (-not (Test-Path $tlb)) { throw "Missing TLB: $tlb" }
    $hr = [TlbReg]::Register($tlb)
    Write-Host ("RegisterTypeLib({0}) => HRESULT 0x{1:X8}" -f $tlb, ($hr -band 0xFFFFFFFF))
    if ($hr -ne 0) { throw "RegisterTypeLib failed for $tlb with HRESULT $hr" }
}

Write-Host "`nDone! Verify keys:"
foreach ($g in $guids) {
    reg query "HKLM\SOFTWARE\Classes\TypeLib\$g\1.0" /s
}
