# claude-sdk-cli installer for Windows
#
# Installs claude-sdk-cli for the current user on native Windows (x64, or ARM64 through
# x64 emulation). From a checkout or extracted source archive:
#     powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
# Without a checkout, the script downloads the source from GitHub itself:
#     powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1 | iex"
# With options, run it as a script block:
#     & ([scriptblock]::Create((irm https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1))) --ref v0.3.2 --update-path
#
# Everything runs inside functions, and the script never calls exit when it was
# piped into iex, so a failure doesn't close the caller's PowerShell window.
# This file is plain ASCII so that Windows PowerShell 5.1 reads it correctly.

$ClaudeSdkCliRepo = 'https://github.com/sparrowzhou/claude-sdk-cli'
$ClaudeSdkCliInstaller = 'https://raw.githubusercontent.com/sparrowzhou/claude-sdk-cli/main/install.ps1'

function Show-ClaudeSdkCliUsage {
    @(
        'Usage: install.ps1 [--ref REF] [--update-path]',
        'Installs the client into your user account on native Windows.',
        '',
        '  --ref REF      Download and install this branch, tag, or commit from GitHub',
        '                 instead of using a local checkout (same as CLAUDE_SDK_CLI_REF=REF).',
        '                 When the script is piped into iex, the default is main.',
        '  --update-path  If new terminals cannot find claude-sdk-cli, add its directory to',
        '                 your user PATH. Without it, your PATH is left alone.'
    ) | ForEach-Object { Write-Host $_ }
}

function Test-ClaudeSdkCliSource([string]$Path) {
    return (Test-Path -LiteralPath (Join-Path $Path 'pyproject.toml') -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $Path 'uv.lock') -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $Path 'src\claude_sdk_cli') -PathType Container)
}

# The first directory in search path $SearchPath that holds claude-sdk-cli.exe.
# Relative entries are skipped: they depend on the current directory.
function Find-ClaudeSdkCliOnPath([string]$SearchPath) {
    foreach ($entry in ($SearchPath -split ';')) {
        $entry = [Environment]::ExpandEnvironmentVariables($entry.Trim().Trim('"'))
        if (-not $entry -or -not [IO.Path]::IsPathRooted($entry)) { continue }
        if (Test-Path -LiteralPath (Join-Path $entry 'claude-sdk-cli.exe') -PathType Leaf) {
            return $entry
        }
    }
    return $null
}

function Test-SameDirectory([string]$Left, [string]$Right) {
    try {
        $a = [IO.Path]::GetFullPath($Left).TrimEnd('\')
        $b = [IO.Path]::GetFullPath($Right).TrimEnd('\')
        return [string]::Equals($a, $b, [StringComparison]::OrdinalIgnoreCase)
    } catch {
        return $false
    }
}

# Adds $Directory to the user PATH in the registry, keeping %VARIABLE% references in
# the existing value, and tells running programs such as Explorer that it changed.
function Add-ClaudeSdkCliUserPath([string]$Directory) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    try {
        $current = $key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        foreach ($entry in ($current -split ';')) {
            if ($entry -and (Test-SameDirectory ([Environment]::ExpandEnvironmentVariables($entry)) $Directory)) {
                return 'present'
            }
        }
        $value = if ($current) { $current.TrimEnd(';') + ';' + $Directory } else { $Directory }
        $key.SetValue('Path', $value, [Microsoft.Win32.RegistryValueKind]::ExpandString)
    } finally {
        $key.Close()
    }
    # Setting any user variable through .NET broadcasts WM_SETTINGCHANGE.
    [Environment]::SetEnvironmentVariable('CLAUDE_SDK_CLI_PATH_REFRESH', '1', 'User')
    [Environment]::SetEnvironmentVariable('CLAUDE_SDK_CLI_PATH_REFRESH', $null, 'User')
    return 'added'
}

# Reports whether new terminals find the command in $BinDir, and with --update-path
# makes them find it. $CallerPath is the PATH the caller started the installer with.
function Write-ClaudeSdkCliPathStatus([string]$BinDir, [string]$CallerPath, [bool]$UpdatePath) {
    $cli = Join-Path $BinDir 'claude-sdk-cli.exe'
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $newTerminals = "$machinePath;$userPath"
    $found = Find-ClaudeSdkCliOnPath $newTerminals
    if ($found -and (Test-SameDirectory $found $BinDir)) {
        if ($UpdatePath) {
            Write-Host ''
            Write-Host "$BinDir is already on your PATH, so it was not changed."
        }
        if (-not (Find-ClaudeSdkCliOnPath $CallerPath)) {
            Write-Host ''
            Write-Host 'This terminal started before that, so open a new one first.'
        }
        Write-Host ''
        Write-Host 'Start from your project directory with claude-sdk-cli.'
        return
    }
    if ($found) {
        Write-Warning "another claude-sdk-cli in $found comes first on your PATH, so typing claude-sdk-cli runs that copy, not this one. Remove the other copy, or run $cli"
        if ($UpdatePath) { Write-Host '--update-path left your PATH unchanged.' }
        return
    }
    $current = '$env:Path = "' + $BinDir + ';$env:Path"'
    Write-Warning "claude-sdk-cli is installed in $BinDir, which is not on your PATH, so typing claude-sdk-cli in a new terminal is not recognized."
    if ($UpdatePath) {
        $result = Add-ClaudeSdkCliUserPath $BinDir
        Write-Host ''
        if ($result -eq 'present') {
            Write-Host "Your user PATH already lists $BinDir."
        } else {
            Write-Host "Added $BinDir to your user PATH."
        }
        Write-Host 'New terminals will find claude-sdk-cli.'
    } else {
        Write-Host ''
        Write-Host 'So that new terminals find it, run the installer again with --update-path:'
        Write-Host "    & ([scriptblock]::Create((irm $ClaudeSdkCliInstaller))) --update-path"
    }
    Write-Host ''
    Write-Host 'To use it in this terminal now, run:'
    Write-Host "    $current"
    Write-Host 'Terminals that are already open keep their old PATH until you run that line in them or open new ones.'
    Write-Host ''
    Write-Host "Until then, start it as $cli"
}

# Runs a native program and shows its output. Windows PowerShell 5.1 turns each line a
# program writes to stderr into an error record, which stops the script when the caller
# set $ErrorActionPreference to Stop, so stderr is shown as plain text instead. The
# output is written with Write-Host, not to the pipeline, so it never becomes a
# function's result, and a caller can still capture it with *>&1.
function Invoke-ClaudeSdkCliNative([scriptblock]$Command) {
    $ErrorActionPreference = 'Continue'
    & $Command 2>&1 | ForEach-Object {
        if ($_ -is [Management.Automation.ErrorRecord]) { Write-Host $_.Exception.Message } else { Write-Host "$_" }
    }
}

function Invoke-ClaudeSdkCliChecked([string]$What, [scriptblock]$Command) {
    Invoke-ClaudeSdkCliNative $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed with exit code $LASTEXITCODE." }
}

function Install-ClaudeSdkCli([string[]]$Arguments, [string]$ScriptPath) {
    # Saved before anything changes PATH: this is what the caller's shell searches.
    $callerPath = $env:Path
    $updatePath = $false
    $pause = $false
    $removeSelf = $false
    $waitFor = @()
    $ref = $env:CLAUDE_SDK_CLI_REF
    $index = 0
    while ($index -lt $Arguments.Count) {
        $argument = $Arguments[$index]
        switch -regex ($argument) {
            '^(--help|-h|-Help|/\?)$' { Show-ClaudeSdkCliUsage; return 0 }
            '^(--update-path|-UpdatePath)$' { $updatePath = $true }
            '^(--ref|-Ref)$' {
                if ($index + 1 -ge $Arguments.Count) { Show-ClaudeSdkCliUsage; return 2 }
                $index++
                $ref = $Arguments[$index]
            }
            '^--ref=' { $ref = $argument.Substring(6) }
            # Used by claude-sdk-cli --update, which can't replace itself while it runs.
            '^--wait-pid$' {
                if ($index + 1 -ge $Arguments.Count) { Show-ClaudeSdkCliUsage; return 2 }
                $index++
                $waitFor += [int]$Arguments[$index]
            }
            '^--pause$' { $pause = $true }
            '^--remove-self$' { $removeSelf = $true }
            default { Show-ClaudeSdkCliUsage; return 2 }
        }
        $index++
    }
    # Cmdlet failures go to the catch below. Native programs run through
    # Invoke-ClaudeSdkCliNative, which relaxes this for their stderr.
    $ErrorActionPreference = 'Stop'
    try {
        if ($ref -and ($ref -notmatch '^[A-Za-z0-9._/-]+$' -or $ref.StartsWith('-') -or $ref.Contains('..'))) {
            throw "Invalid ref: $ref"
        }
        if ($env:OS -ne 'Windows_NT') {
            throw 'This installer is for native Windows. On Linux and macOS, use install.sh.'
        }
        $build = [Environment]::OSVersion.Version.Build
        if ($build -lt 17763) {
            throw 'The bundled Claude engine requires Windows 10 version 1809 or later, or Windows Server 2019 or later.'
        }
        # A 32-bit PowerShell on 64-bit Windows reports the real machine here.
        $machine = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
        $python = if ($env:CLAUDE_SDK_PYTHON) { $env:CLAUDE_SDK_PYTHON } else { '3.12' }
        switch ($machine) {
            'AMD64' { }
            'ARM64' {
                # The Claude Agent SDK publishes no Windows ARM64 wheel, so use x64 Python,
                # which Windows 11 on ARM runs through emulation.
                if (-not $env:CLAUDE_SDK_PYTHON) { $python = 'cpython-3.12-windows-x86_64-none' }
                Write-Host 'Note: this is an ARM64 PC, so the x64 build will be installed and run through emulation.'
            }
            default { throw 'The bundled Claude engine requires 64-bit Windows on x64 or ARM64.' }
        }

        foreach ($id in $waitFor) {
            Write-Host 'Waiting for claude-sdk-cli to exit...'
            Wait-Process -Id $id -ErrorAction SilentlyContinue
        }

        # Use the checkout this script lives in, unless a ref was requested. When the
        # script is piped into iex, or saved on its own, it downloads the source instead.
        $src = $null
        if (-not $ref -and $ScriptPath -and (Split-Path -Leaf $ScriptPath) -eq 'install.ps1') {
            $candidate = Split-Path -Parent $ScriptPath
            if (Test-ClaudeSdkCliSource $candidate) { $src = $candidate }
        }
        if (-not $src -and -not $ref) { $ref = 'main' }

        $uvBin = if ($env:XDG_BIN_HOME) { $env:XDG_BIN_HOME } else { Join-Path $HOME '.local\bin' }
        if (-not [IO.Path]::IsPathRooted($uvBin)) { throw 'The uv binary directory must be absolute.' }
        $env:Path = "$uvBin;$env:Path"
        $work = Join-Path ([IO.Path]::GetTempPath()) ('claude-sdk-cli-install-' + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $work | Out-Null
        # Windows PowerShell 5.1 may not offer TLS 1.2 by default, and its progress bar
        # slows downloads down a lot.
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = 'SilentlyContinue'
        try {
            if (-not $src) {
                Write-Host "Downloading claude-sdk-cli $ref from $ClaudeSdkCliRepo"
                $archive = Join-Path $work 'source.zip'
                try {
                    Invoke-WebRequest -UseBasicParsing -Uri "$ClaudeSdkCliRepo/archive/$ref.zip" -OutFile $archive
                } catch {
                    throw "Could not download $ref. Check that the branch, tag, or commit exists."
                }
                $extracted = Join-Path $work 'extracted'
                Expand-Archive -LiteralPath $archive -DestinationPath $extracted
                $top = @(Get-ChildItem -LiteralPath $extracted -Directory)
                if ($top.Count -ne 1 -or -not (Test-ClaudeSdkCliSource $top[0].FullName)) {
                    throw "The archive for $ref is not a claude-sdk-cli source tree."
                }
                $src = $top[0].FullName
            }

            if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
                $uvInstaller = Join-Path $work 'uv-install.ps1'
                Invoke-WebRequest -UseBasicParsing -Uri 'https://astral.sh/uv/install.ps1' -OutFile $uvInstaller
                $env:UV_NO_MODIFY_PATH = '1'
                $env:UV_INSTALL_DIR = $uvBin
                try {
                    Invoke-ClaudeSdkCliChecked 'Installing uv' {
                        powershell.exe -NoProfile -ExecutionPolicy Bypass -File $uvInstaller
                    }
                } finally {
                    Remove-Item Env:UV_NO_MODIFY_PATH, Env:UV_INSTALL_DIR -ErrorAction SilentlyContinue
                }
            }

            $constraints = Join-Path $work 'constraints.txt'
            Push-Location -LiteralPath $src
            try {
                # --output-file, not >, which Windows PowerShell writes as UTF-16.
                Invoke-ClaudeSdkCliChecked 'uv export' {
                    uv export --locked --no-dev --no-hashes --no-emit-project --quiet --output-file $constraints
                }
                Invoke-ClaudeSdkCliChecked 'uv tool install' {
                    uv tool install --force --python $python --no-build-package claude-agent-sdk --constraints $constraints .
                }
                $binDir = & {
                    $ErrorActionPreference = 'Continue'
                    uv tool dir --bin 2>$null
                } | Select-Object -Last 1
                if ($LASTEXITCODE -ne 0 -or -not $binDir) { throw 'uv tool dir failed.' }
                $binDir = "$binDir".Trim()
            } finally {
                Pop-Location
            }
            $cli = Join-Path $binDir 'claude-sdk-cli.exe'
            Invoke-ClaudeSdkCliChecked 'claude-sdk-cli --version' { & $cli --version }
            # With the caller's PATH, so the doctor sees what the caller's shell will see.
            $installerPath = $env:Path
            $env:Path = $callerPath
            try {
                Invoke-ClaudeSdkCliNative { & $cli --doctor }
            } finally {
                $env:Path = $installerPath
            }
            Write-ClaudeSdkCliPathStatus $binDir $callerPath $updatePath
        } finally {
            Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
        }
        return 0
    } catch {
        Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
        return 1
    } finally {
        # Only for the copy claude-sdk-cli --update downloaded into its own temp folder.
        if ($removeSelf -and $ScriptPath -and (Split-Path -Leaf (Split-Path -Parent $ScriptPath)) -like 'claude-sdk-cli-update-*') {
            Remove-Item -LiteralPath (Split-Path -Parent $ScriptPath) -Recurse -Force -ErrorAction SilentlyContinue
        }
        if ($pause) { Read-Host 'Press Enter to close this window' | Out-Null }
    }
}

# $PSCommandPath names this file only when it runs with -File or as .\install.ps1. Piped
# into iex or run as a script block, it is empty or names the caller's own script.
$ClaudeSdkCliScript = if ($PSCommandPath -and (Split-Path -Leaf $PSCommandPath) -eq 'install.ps1') { $PSCommandPath } else { $null }
# The status is the function's last output; anything before it would only be stray text.
$ClaudeSdkCliStatus = [int](Install-ClaudeSdkCli -Arguments @($args) -ScriptPath $ClaudeSdkCliScript | Select-Object -Last 1)
if ($ClaudeSdkCliScript) {
    exit $ClaudeSdkCliStatus
}
$global:LASTEXITCODE = $ClaudeSdkCliStatus
