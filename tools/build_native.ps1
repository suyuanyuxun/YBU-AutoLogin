param([string]$ZigPath = "", [string]$Python = "python")
# Build the freestanding native YBU guard (Windows x64). Requires Zig 0.15+.
$ErrorActionPreference = "Stop"
if (-not $ZigPath) {
    if ($env:ZIG_EXE) { $ZigPath = $env:ZIG_EXE }
    else {
        $cmd = Get-Command zig -ErrorAction SilentlyContinue
        if ($cmd) { $ZigPath = $cmd.Source }
        else {
            $guess = & $Python -c "import ziglang,os; print(os.path.join(os.path.dirname(ziglang.__file__),'zig.exe'))" 2>$null
            if ($LASTEXITCODE -eq 0 -and $guess -and (Test-Path -LiteralPath $guess)) { $ZigPath = $guess }
        }
    }
}
if (-not $ZigPath -or -not (Test-Path -LiteralPath $ZigPath)) { throw "Zig not found. Install Zig or pass -ZigPath C:\path\to\zig.exe (or set ZIG_EXE)." }
$zig = (Resolve-Path -LiteralPath $ZigPath).Path
$zigRoot = Split-Path -Parent $zig
$resourceDir = Join-Path $zigRoot "lib"
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $root "native\ybu_daemon.c"
$outDir = Join-Path $root "native\build"
New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$obj = Join-Path $outDir "ybu_daemon.obj"
$exe = Join-Path $outDir "YBU-Daemon.exe"
$cflags = @("cc","-target","x86_64-windows-gnu","-std=gnu11","-O2","-Os","-fno-stack-protector","-fno-stack-check","-mno-stack-arg-probe","-fno-asynchronous-unwind-tables","-fno-ident","-fno-builtin","-resource-dir=$resourceDir","-Wall","-Wextra","-Wno-unused-parameter","-Wno-unused-function")
& $zig @cflags -c $src -o $obj
if ($LASTEXITCODE -ne 0) { throw "Native compile failed." }
$lflags = @("cc","-target","x86_64-windows-gnu","-nostdlib","-s","-Wl,-e,mainCRTStartup","-Wl,--subsystem,windows","-o",$exe,$obj,"-lkernel32","-lws2_32","-lwlanapi","-lcrypt32","-liphlpapi","-ladvapi32")
& $zig @lflags
if ($LASTEXITCODE -ne 0) { throw "Native link failed." }
$item = Get-Item -LiteralPath $exe
Write-Output ("Built {0} ({1} bytes)" -f $exe, $item.Length)
& $exe --version
