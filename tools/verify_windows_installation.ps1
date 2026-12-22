#Requires -Version 5.1
# Read-only checks for one disposable x64 Windows account. Output is a JSON receipt, not an installer.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Payload','Clean','Installed','BeforeUpgrade','Upgraded','Uninstalled')]
    [string]$Stage,
    [Parameter(Mandatory)][string]$InstallDir,
    [string]$Previous,
    [ValidateNotNullOrEmpty()][string]$Manifest
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# In Windows PowerShell 5.1, -File may bind parameter defaults before setting PSScriptRoot.
if (!$PSBoundParameters.ContainsKey('Manifest')) { $Manifest = Join-Path $PSScriptRoot 'setup-inventory.json' }

function Read-JsonFile([string]$Path) {
    [IO.File]::ReadAllText((Get-Item -LiteralPath $Path).FullName) | ConvertFrom-Json
}

function Get-Digest([string[]]$Values) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes(($Values | ConvertTo-Json -Compress))
        [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '')
    } finally { $sha.Dispose() }
}

function Measure-Payload($Build, [string]$Root) {
    $seen = @{}
    foreach ($entry in $Build.inventory) {
        $name = $entry.path
        if ($name -notmatch '^[^\\/:]+(/[^\\/:]+)*$' -or $name -match '(^|/)\.{1,2}(/|$)' -or
            $seen.ContainsKey($name) -or $entry.sha256 -notmatch '^[0-9a-f]{64}$') {
            throw 'Invalid or duplicate payload entry.'
        }
        $seen[$name] = $true
        $file = [IO.Path]::GetFullPath((Join-Path $Root $name))
        if (!$file.StartsWith($Root + '\', [StringComparison]::OrdinalIgnoreCase) -or
            !(Test-Path -LiteralPath $file -PathType Leaf) -or
            (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $entry.sha256) {
            throw "Missing or different payload file: $name"
        }
    }
    foreach ($required in 'xwechat.exe','resources/app.asar','resources/backend/wechat-backend.exe','resources/ui/index.html') {
        if (!$seen.ContainsKey($required)) { throw "Missing manifest entry: $required" }
    }
    $seen.Count
}

function Get-SampleFingerprint([string]$Profile, [string]$InstallPath, [switch]$BeforeUpgrade) {
    $settings = Read-JsonFile (Join-Path $Profile 'desktop-settings.json')
    if ($settings.outputDir -isnot [string] -or $settings.closeBehavior -isnot [string]) {
        throw 'Invalid output directory or close behavior.'
    }
    $behavior = $settings.closeBehavior
    # Compare the 1.6.x value as migrated by validateCloseBehavior, without editing the profile.
    if ($BeforeUpgrade -and $behavior -ceq 'exit') { $behavior = 'quit' }
    if ($behavior -cnotin 'ask','tray','quit') { throw 'Invalid output directory or close behavior.' }
    $output = $settings.outputDir
    if (!$output) { $output = Join-Path $Profile 'output' }
    if ($output -notmatch '^[A-Za-z]:[\\/]') { throw 'Use a local synthetic output folder.' }
    $output = [IO.Path]::GetFullPath($output).TrimEnd('\')
    foreach ($location in $Profile, $output) {
        if ($location -eq $InstallPath -or $location.StartsWith($InstallPath + '\', [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Stop: the profile or output is inside the installation directory.'
        }
    }
    $db = Join-Path $output 'databases\wxid_c1bench'
    if ((Read-JsonFile (Join-Path $db 'account.json')).username -cne 'wxid_c1bench') {
        throw 'Expected the synthetic account.'
    }
    $hashes = foreach ($file in 'account.json','contact.db','session.db','message_0.db') {
        (Get-FileHash -LiteralPath (Join-Path $db $file) -Algorithm SHA256).Hash
    }
    Get-Digest (@($Profile, $output, $behavior) + $hashes)
}

if (![Environment]::Is64BitProcess -or $InstallDir -notmatch '^[A-Za-z]:[\\/].+') {
    throw 'Use 64-bit PowerShell and an absolute local installation directory.'
}
$root = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
if ($root.Length -le 3) { throw 'A drive root is not an installation directory.' }
$build = Read-JsonFile $Manifest
if ($build.format -ne 'nsis-x64' -or $build.artifactSha256 -notmatch '^[0-9a-f]{64}$' -or
    $build.version -notmatch '^\d+\.\d+\.\d+$' -or $build.payloadFiles -ne $build.inventory.Count) {
    throw 'Invalid NSIS manifest.'
}
$guid = ([guid]$build.guid).ToString()
$record = [ordered]@{
    stage = $Stage
    utc = [DateTime]::UtcNow.ToString('o')
    setupSha256 = $build.artifactSha256
    location = Get-Digest @($env:COMPUTERNAME, $env:APPDATA, $root.ToLowerInvariant())
    installedVersion = $null
    checkedFiles = 0
    sample = $null
}
$priorStages = @{ Installed = @('Clean'); Upgraded = @('BeforeUpgrade'); Uninstalled = @('Installed','Upgraded') }
if ($priorStages.ContainsKey($Stage)) {
    if (!$Previous) { throw 'This stage requires a previous JSON receipt.' }
    $prior = Read-JsonFile $Previous
    if ($prior.stage -notin $priorStages[$Stage] -or $prior.location -ne $record.location -or
        $prior.setupSha256 -ne $record.setupSha256) { throw 'Wrong previous stage, machine, user, directory or build.' }
    if ($Stage -eq 'Upgraded' -and (!$prior.installedVersion -or [version]$prior.installedVersion -ge [version]$build.version)) {
        throw 'Missing or invalid previous release.'
    }
    if ($Stage -eq 'Uninstalled' -and ($prior.installedVersion -ne $build.version -or $prior.checkedFiles -ne $build.payloadFiles)) {
        throw 'The prior receipt does not attest to the installed payload.'
    }
} elseif ($Previous) { throw 'This stage does not take a previous receipt.' }

if ($Stage -eq 'Payload') {
    $record.checkedFiles = Measure-Payload $build $root
    $record | ConvertTo-Json
    return
}

if ($env:WECHAT_TOOL_DATA_DIR -or $env:WECHAT_TOOL_OUTPUT_DIR) { throw 'Use a clean, non-development Windows session.' }
foreach ($name in 'xwechat','wechat-backend') {
    if ([Diagnostics.Process]::GetProcessesByName($name).Length) { throw "Still running: $name" }
}
$setup = Join-Path (Split-Path -Parent (Get-Item -LiteralPath $Manifest).FullName) "xwechat-$($build.version)-Setup.exe"
if ((Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash -ne $build.artifactSha256) {
    throw 'The Setup file does not match this inventory.'
}
$keys = @()
$uninstall = @()
foreach ($base in 'HKCU:\Software','HKLM:\Software','HKCU:\Software\WOW6432Node','HKLM:\Software\WOW6432Node') {
    $key = "$base\$guid"
    $arp = "$base\Microsoft\Windows\CurrentVersion\Uninstall\$guid"
    if (Test-Path -LiteralPath $key) { $keys += Get-ItemProperty -LiteralPath $key }
    if (Test-Path -LiteralPath $arp) { $uninstall += Get-ItemProperty -LiteralPath $arp }
}
$links = @(foreach ($folder in 'Programs','CommonPrograms','DesktopDirectory','CommonDesktopDirectory') {
    $link = Join-Path ([Environment]::GetFolderPath($folder)) 'xwechat.lnk'
    if (Test-Path -LiteralPath $link) { $link }
})
$profiles = @('xwechat','wechat-data-analysis-desktop' | ForEach-Object { Join-Path $env:APPDATA $_ } |
    Where-Object { Test-Path -LiteralPath $_ })
if ($Stage -in 'Clean','Uninstalled') {
    if ($keys.Count -or $uninstall.Count -or $links.Count -or (Test-Path -LiteralPath $root)) {
        throw 'Installation directory, registration or shortcut remains.'
    }
    if ($Stage -eq 'Clean' -and $profiles.Count) { throw 'Existing profile: not a clean installation test.' }
} else {
    if ($keys.Count -ne 1 -or $uninstall.Count -ne 1 -or !$links.Count -or
        $keys[0].InstallLocation -ne $root -or !(Test-Path -LiteralPath "$root\Uninstall xwechat.exe" -PathType Leaf) -or
        !$uninstall[0].UninstallString.StartsWith('"' + $root + '\Uninstall xwechat.exe"', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Missing or unexpected installation records, shortcut or uninstaller.'
    }
    if (!(Test-Path -LiteralPath "$root\xwechat.exe" -PathType Leaf)) { throw 'Missing installed application.' }
    $shell = New-Object -ComObject WScript.Shell
    foreach ($link in $links) {
        if ($shell.CreateShortcut($link).TargetPath -ne "$root\xwechat.exe") {
            throw 'The shortcut does not point to this installation.'
        }
    }
    $record.installedVersion = $uninstall[0].DisplayVersion
    if ($Stage -eq 'BeforeUpgrade') {
        if (!$record.installedVersion -or [version]$record.installedVersion -ge [version]$build.version) {
            throw 'Upgrade requires a strictly older release.'
        }
    } else {
        if ($record.installedVersion -ne $build.version) { throw 'Unexpected installed version.' }
        $record.checkedFiles = Measure-Payload $build $root
    }
}
if ($Stage -ne 'Clean') {
    if ($profiles.Count -ne 1) { throw 'Expected exactly one synthetic profile.' }
    $record.sample = Get-SampleFingerprint $profiles[0] $root -BeforeUpgrade:($Stage -eq 'BeforeUpgrade')
    if ($Stage -in 'Upgraded','Uninstalled' -and $record.sample -ne $prior.sample) {
        throw 'Profile location, output location, close behavior or synthetic database contents changed.'
    }
}
$record | ConvertTo-Json
