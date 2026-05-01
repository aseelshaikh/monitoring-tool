<#
.SYNOPSIS
    btop-style real-time Windows system monitor with LibreHardwareMonitor.
.DESCRIPTION
    Single-screen dashboard with live block-character graphs for CPU, RAM,
    Storage, GPU, Temperatures, Voltages, Fans, and Power.
    Automatically downloads LibreHardwareMonitor if not present.
    Falls back to WMI/nvidia-smi if LHM setup fails.
    Updates in-place — no scrolling. Ctrl+C to quit.
.NOTES
    powershell -ExecutionPolicy Bypass -File monitor.ps1
    First run will download ~2MB LibreHardwareMonitor automatically.
#>

param(
    [double]$Interval = 1.0,
    [string]$LhmDir   = "$env:LOCALAPPDATA\LibreHardwareMonitor",
    [ValidateSet('classic','matrix','synthwave','nord','dracula')]
    [string]$Theme    = 'classic'
)

# ── Themes ───────────────────────────────────────────────────────────────────
# Default 'classic' preserves the original color scheme so unflagged runs are unchanged.

$THEMES = @{
    classic   = @{ header='1;36'; tag='1;32'; cpu='1;32'; ram='1;33'; disk='35'; gpu='1;95'; net_down='1;32'; net_up='1;31'; good='1;32'; warn='1;33'; bad='1;31'; battery='1;32'; dim='90' }
    matrix    = @{ header='1;32'; tag='1;32'; cpu='1;32'; ram='92';   disk='32'; gpu='92';   net_down='1;32'; net_up='92';   good='1;32'; warn='92';   bad='1;32'; battery='92';   dim='2;32' }
    synthwave = @{ header='1;35'; tag='1;95'; cpu='1;95'; ram='1;96'; disk='35'; gpu='1;95'; net_down='96';   net_up='95';   good='92';   warn='93';   bad='91';   battery='96';   dim='90' }
    nord      = @{ header='1;94'; tag='1;94'; cpu='1;96'; ram='1;94'; disk='94'; gpu='1;94'; net_down='96';   net_up='94';   good='1;32'; warn='1;33'; bad='1;31'; battery='1;94'; dim='90' }
    dracula   = @{ header='1;95'; tag='1;95'; cpu='1;92'; ram='1;96'; disk='95'; gpu='1;95'; net_down='92';   net_up='95';   good='1;92'; warn='1;93'; bad='1;91'; battery='92';   dim='90' }
}
$script:T = $THEMES[$Theme]

# ── Encoding setup — MUST run before any Unicode output ──────────────────────

try { chcp 65001 | Out-Null } catch { }
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
try { $OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

# ── Auto-install LibreHardwareMonitor ────────────────────────────────────────

$lhmDll = Join-Path $LhmDir "LibreHardwareMonitorLib.dll"

# Also check legacy path
if (-not (Test-Path $lhmDll)) {
    $legacyPath = "C:\Tools\LibreHardwareMonitor\LibreHardwareMonitorLib.dll"
    if (Test-Path $legacyPath) {
        $lhmDll = $legacyPath
        $LhmDir = "C:\Tools\LibreHardwareMonitor"
    }
}

if (-not (Test-Path $lhmDll)) {
    Write-Host ""
    Write-Host "  LibreHardwareMonitor not found. Downloading..." -ForegroundColor Cyan
    Write-Host ""

    $lhmVersion = "0.9.6"
    $lhmUrl     = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v$lhmVersion/LibreHardwareMonitor.zip"
    $zipPath    = Join-Path $env:TEMP "LibreHardwareMonitor.zip"

    try {
        # Download
        Write-Host "  Downloading from GitHub..." -ForegroundColor Gray
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        (New-Object System.Net.WebClient).DownloadFile($lhmUrl, $zipPath)

        # Extract
        Write-Host "  Extracting to $LhmDir ..." -ForegroundColor Gray
        if (-not (Test-Path $LhmDir)) { New-Item -Path $LhmDir -ItemType Directory -Force | Out-Null }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($zipPath, $LhmDir)

        # Clean up zip
        Remove-Item $zipPath -Force -ErrorAction SilentlyContinue

        $lhmDll = Join-Path $LhmDir "LibreHardwareMonitorLib.dll"

        if (Test-Path $lhmDll) {
            Write-Host "  LibreHardwareMonitor installed successfully!" -ForegroundColor Green
        } else {
            Write-Host "  Warning: DLL not found after extraction. Will use WMI fallback." -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  Download failed: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host "  Continuing with WMI/nvidia-smi fallback..." -ForegroundColor Gray
    }
    Write-Host ""
    Start-Sleep -Seconds 1
}

# ── LibreHardwareMonitor initialization ──────────────────────────────────────

$script:lhmComputer  = $null
$script:lhmAvailable = $false

if (Test-Path $lhmDll) {
    try {
        Add-Type -Path $lhmDll -ErrorAction Stop
        $c = [LibreHardwareMonitor.Hardware.Computer]::new()
        $c.IsCpuEnabled        = $true
        $c.IsGpuEnabled        = $true
        $c.IsMemoryEnabled     = $true
        $c.IsMotherboardEnabled = $true
        $c.IsStorageEnabled    = $true
        $c.Open()
        $script:lhmComputer  = $c
        $script:lhmAvailable = $true
    } catch {
        $script:lhmAvailable = $false
    }
}

# ── Setup ────────────────────────────────────────────────────────────────────

$ESC = [char]27
$HistorySize = 120

# Box drawing — [string] so multiplication works in PS 5.1
$TL = [string][char]0x256D; $TR = [string][char]0x256E; $BL = [string][char]0x2570; $BR = [string][char]0x256F
$H  = [string][char]0x2500; $V  = [string][char]0x2502
$LT = [string][char]0x251C; $RT = [string][char]0x2524

# History buffers
$cpuHist     = [System.Collections.Generic.List[double]]::new()
$ramHist     = [System.Collections.Generic.List[double]]::new()
$gpuHist     = [System.Collections.Generic.List[double]]::new()
$cpuTempHist = [System.Collections.Generic.List[double]]::new()
$gpuTempHist = [System.Collections.Generic.List[double]]::new()
$netDownHist = [System.Collections.Generic.List[double]]::new()
$netUpHist   = [System.Collections.Generic.List[double]]::new()

function Push-Hist([System.Collections.Generic.List[double]]$L, [double]$V) {
    $L.Add($V)
    while ($L.Count -gt $script:HistorySize) { $L.RemoveAt(0) }
}

# ── ANSI helpers ─────────────────────────────────────────────────────────────

function C([string]$T, [string]$Code) { return "$ESC[$($Code)m$T$ESC[0m" }

function BrailleGraph([System.Collections.Generic.List[double]]$Values, [int]$Width, [int]$Height, [double]$MaxVal, [string]$ColorCode) {
    # Braille U+2800-U+28FF: each char = 2 data columns x 4 dot rows
    # Left column dots (bottom->top): dot7=0x40, dot3=0x04, dot2=0x02, dot1=0x01
    # Right column dots (bottom->top): dot8=0x80, dot6=0x20, dot5=0x10, dot4=0x08
    $lD = @(0x40, 0x04, 0x02, 0x01)
    $rD = @(0x80, 0x20, 0x10, 0x08)
    $tDots = $Height * 4
    $dW = $Width * 2

    # Force proper array from List (PS 5.1 safe)
    $src = $Values.ToArray()
    $srcLen = $src.Length

    # Pad/trim to data width
    $pts = [double[]]::new($dW)
    if ($srcLen -ge $dW) {
        $skip = $srcLen - $dW
        for ($j = 0; $j -lt $dW; $j++) { $pts[$j] = [double]$src[$skip + $j] }
    } else {
        $off = $dW - $srcLen
        for ($j = 0; $j -lt $srcLen; $j++) { $pts[$off + $j] = [double]$src[$j] }
    }

    # Compute fill heights (how many dot-rows to fill from bottom)
    $ht = [int[]]::new($dW)
    for ($i = 0; $i -lt $dW; $i++) {
        if ($MaxVal -gt 0 -and [double]$pts[$i] -gt 0) {
            $norm = [Math]::Max(0.0, [Math]::Min([double]$pts[$i] / $MaxVal, 1.0))
            $ht[$i] = [Math]::Max(1, [int]([Math]::Round($norm * $tDots)))
        }
    }

    # Build character rows (top to bottom)
    $rows = [System.Collections.Generic.List[string]]::new()
    for ($r = 0; $r -lt $Height; $r++) {
        $base = ($Height - 1 - $r) * 4
        $sb = [System.Text.StringBuilder]::new($Width)
        for ($c = 0; $c -lt $Width; $c++) {
            [int]$b = 0x2800
            [int]$lh = $ht[$c * 2]
            [int]$rh = $ht[$c * 2 + 1]
            if (($base)     -lt $lh) { $b = $b -bor $lD[0] }
            if (($base + 1) -lt $lh) { $b = $b -bor $lD[1] }
            if (($base + 2) -lt $lh) { $b = $b -bor $lD[2] }
            if (($base + 3) -lt $lh) { $b = $b -bor $lD[3] }
            if (($base)     -lt $rh) { $b = $b -bor $rD[0] }
            if (($base + 1) -lt $rh) { $b = $b -bor $rD[1] }
            if (($base + 2) -lt $rh) { $b = $b -bor $rD[2] }
            if (($base + 3) -lt $rh) { $b = $b -bor $rD[3] }
            $null = $sb.Append([string][char]$b)
        }
        $rows.Add((C ($sb.ToString()) $ColorCode))
    }
    return ,@($rows)
}

function ProgressBar([double]$Pct, [int]$Width, [string]$FillColor, [string]$EmptyColor) {
    $filled = [int]([Math]::Round($Pct / 100 * $Width))
    $filled = [Math]::Max(0, [Math]::Min($filled, $Width))
    $empty  = $Width - $filled
    $fStr   = [string]([char]0x2588) * $filled
    $eStr   = [string]([char]0x2500) * $empty
    return "$(C $fStr $FillColor)$(C $eStr $EmptyColor)"
}

function HLine([int]$W) { return [string]$H * $W }

function BoxTop([int]$W, [string]$Title, [string]$TitleColor) {
    $inner = $W - 2
    if ($Title) {
        $tLen = $Title.Length + 2
        $left = 2
        $right = $inner - $left - $tLen
        if ($right -lt 0) { $right = 0 }
        return "$TL$(HLine $left) $(C $Title $TitleColor) $(HLine $right)$TR"
    }
    return "$TL$(HLine $inner)$TR"
}

function BoxBot([int]$W) { return "$BL$(HLine ($W - 2))$BR" }
function BoxMid([int]$W) { return "$LT$(HLine ($W - 2))$RT" }

function PadRight([string]$S, [int]$W) {
    if ($S.Length -ge $W) { return $S.Substring(0, $W) }
    return $S + (' ' * ($W - $S.Length))
}

function BoxLine([string]$Content, [int]$W) {
    $visible = $Content -replace "$ESC\[[0-9;]*m", ''
    $pad = $W - 2 - $visible.Length
    if ($pad -lt 0) { $pad = 0 }
    return "$V$Content$(' ' * $pad)$V"
}

# ── LHM sensor cache (refreshed each tick) ──────────────────────────────────

$script:lhm = @{
    CpuTotal     = 0.0;     CpuCores     = @()
    CpuPkgTemp   = $null;   CpuMaxTemp   = $null
    CpuPower     = $null;   CpuClock     = $null
    GpuName      = '';      GpuLoad      = 0.0
    GpuTemp      = $null;   GpuHotSpot   = $null;  GpuMemJunc  = $null
    GpuVoltage   = $null;   GpuPower     = $null
    GpuClockCore = $null;   GpuClockMem  = $null
    GpuVramUsed  = $null;   GpuVramTotal = $null;   GpuVramPct  = $null
    RamUsed      = $null;   RamAvail     = $null;   RamPct      = $null
    Temps        = @{};     Voltages     = @{};     Fans        = @{};  Powers = @{}
}

function Update-Lhm {
    if (-not $script:lhmAvailable) { return }
    $d = $script:lhm
    $temps = @{}; $volts = @{}; $fans = @{}; $powers = @{}
    $cores = [System.Collections.Generic.List[double]]::new()

    foreach ($hw in $script:lhmComputer.Hardware) {
        $hw.Update()
        foreach ($sub in $hw.SubHardware) { $sub.Update() }

        $hwT = $hw.HardwareType.ToString()
        $hwN = $hw.Name

        # Process sensors from main hardware + sub-hardware
        $allSensors = @($hw.Sensors)
        foreach ($sub in $hw.SubHardware) { $allSensors += $sub.Sensors }

        foreach ($s in $allSensors) {
            $sT = $s.SensorType.ToString()
            $sN = $s.Name; $sV = $s.Value
            if ($null -eq $sV) { continue }
            $v = [double]$sV
            $label = "$hwN/$sN"

            switch ($sT) {
                'Temperature' {
                    $temps[$label] = [Math]::Round($v, 1)
                    if ($hwT -eq 'Cpu') {
                        if ($sN -match 'Package|Tctl')    { $d.CpuPkgTemp = [Math]::Round($v, 1) }
                        elseif ($sN -match 'Max')         { $d.CpuMaxTemp = [Math]::Round($v, 1) }
                    }
                    if ($hwT -match 'Gpu') {
                        if ($sN -eq 'GPU Core')                  { $d.GpuTemp     = [Math]::Round($v, 1) }
                        elseif ($sN -eq 'GPU Hot Spot')          { $d.GpuHotSpot  = [Math]::Round($v, 1) }
                        elseif ($sN -match 'Memory Junction')    { $d.GpuMemJunc  = [Math]::Round($v, 1) }
                    }
                }
                'Voltage' {
                    if ($v -gt 0 -and $v -lt 20) { $volts[$label] = [Math]::Round($v, 3) }
                    if ($hwT -match 'Gpu' -and $sN -eq 'GPU Core') { $d.GpuVoltage = [Math]::Round($v, 3) }
                }
                'Load' {
                    if ($hwT -eq 'Cpu') {
                        if ($sN -eq 'CPU Total') { $d.CpuTotal = [Math]::Round($v, 1) }
                        elseif ($sN -match 'CPU Core|Thread') { $cores.Add([Math]::Round($v, 1)) }
                    }
                    if ($hwT -match 'Gpu') {
                        if ($sN -eq 'GPU Core')        { $d.GpuLoad   = [Math]::Round($v, 1) }
                        if ($sN -match 'GPU Memory$')  { $d.GpuVramPct = [Math]::Round($v, 1) }
                    }
                    if ($hwT -eq 'Memory' -and $sN -eq 'Memory') { $d.RamPct = [Math]::Round($v, 1) }
                }
                'Power' {
                    $powers[$label] = [Math]::Round($v, 1)
                    if ($hwT -match 'Gpu')                          { $d.GpuPower = [Math]::Round($v, 1) }
                    if ($hwT -eq 'Cpu' -and $sN -match 'Package')  { $d.CpuPower = [Math]::Round($v, 1) }
                }
                'Clock' {
                    if ($hwT -match 'Gpu') {
                        if ($sN -eq 'GPU Core')   { $d.GpuClockCore = [Math]::Round($v, 0) }
                        if ($sN -eq 'GPU Memory') { $d.GpuClockMem  = [Math]::Round($v, 0) }
                    }
                    if ($hwT -eq 'Cpu' -and $sN -match 'Core #1$') { $d.CpuClock = [Math]::Round($v, 0) }
                }
                'SmallData' {
                    if ($hwT -match 'Gpu') {
                        if ($sN -eq 'GPU Memory Used')  { $d.GpuVramUsed  = [Math]::Round($v, 0) }
                        if ($sN -eq 'GPU Memory Total') { $d.GpuVramTotal = [Math]::Round($v, 0) }
                    }
                }
                'Data' {
                    if ($hwT -eq 'Memory') {
                        if ($sN -eq 'Memory Used')      { $d.RamUsed  = [Math]::Round($v, 2) }
                        if ($sN -eq 'Memory Available')  { $d.RamAvail = [Math]::Round($v, 2) }
                    }
                }
                'Fan' {
                    if ($v -gt 0) { $fans[$label] = [Math]::Round($v, 0) }
                }
            }
        }

        if ($hwT -match 'GpuNvidia|GpuAmd') { $d.GpuName = $hwN }
    }

    $d.CpuCores  = @($cores)
    $d.Temps     = $temps
    $d.Voltages  = $volts
    $d.Fans      = $fans
    $d.Powers    = $powers
}

# ── Data collectors (LHM → WMI/nvidia-smi fallback) ─────────────────────────

function Get-CpuPercent {
    if ($script:lhmAvailable -and $script:lhm.CpuTotal -gt 0) { return $script:lhm.CpuTotal }
    try {
        $p = (Get-CimInstance Win32_Processor -ErrorAction Stop | Measure-Object LoadPercentage -Average).Average
        if ($null -eq $p) { return 0.0 }
        return [double]$p
    } catch { return 0.0 }
}

function Get-CpuCores {
    if ($script:lhmAvailable -and $script:lhm.CpuCores.Count -gt 0) { return $script:lhm.CpuCores }
    try {
        $cores = Get-CimInstance Win32_Processor -ErrorAction Stop
        $result = @()
        foreach ($c in $cores) { $result += [double]$c.LoadPercentage }
        return $result
    } catch { return @() }
}

function Get-CpuName {
    try {
        return (Get-CimInstance Win32_Processor -ErrorAction Stop | Select-Object -First 1).Name.Trim()
    } catch { return "Unknown CPU" }
}

function Get-RamInfo {
    if ($script:lhmAvailable -and $null -ne $script:lhm.RamUsed) {
        $totalGB = [Math]::Round($script:lhm.RamUsed + $script:lhm.RamAvail, 2)
        $pct = if ($totalGB -gt 0) { [Math]::Round(($script:lhm.RamUsed / $totalGB) * 100, 1) } else { 0 }
        return @{ Percent = $pct; UsedGB = $script:lhm.RamUsed; TotalGB = $totalGB }
    }
    try {
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
        $totalKB = [double]$os.TotalVisibleMemorySize
        $freeKB  = [double]$os.FreePhysicalMemory
        $usedKB  = $totalKB - $freeKB
        $pct     = if ($totalKB -gt 0) { ($usedKB / $totalKB) * 100 } else { 0 }
        return @{ Percent = [Math]::Round($pct,1); UsedGB = [Math]::Round($usedKB/1048576,2); TotalGB = [Math]::Round($totalKB/1048576,2) }
    } catch { return @{ Percent = 0; UsedGB = 0; TotalGB = 0 } }
}

function Get-DiskInfo {
    try {
        $disks = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" -ErrorAction Stop
        $result = @()
        foreach ($d in $disks) {
            $t = [Math]::Round([double]$d.Size/1GB,1)
            $f = [Math]::Round([double]$d.FreeSpace/1GB,1)
            $u = [Math]::Round($t - $f, 1)
            $p = if ($t -gt 0) { [Math]::Round(($u/$t)*100,1) } else { 0 }
            $result += @{ Drive=$d.DeviceID; Percent=$p; UsedGB=$u; TotalGB=$t }
        }
        return $result
    } catch { return @() }
}

function Get-GpuInfo {
    if ($script:lhmAvailable -and $script:lhm.GpuName) {
        return @{
            Name      = $script:lhm.GpuName
            UsagePct  = $script:lhm.GpuLoad
            VramUsed  = $(if ($null -ne $script:lhm.GpuVramUsed)  { $script:lhm.GpuVramUsed }  else { 0 })
            VramTotal = $(if ($null -ne $script:lhm.GpuVramTotal) { $script:lhm.GpuVramTotal } else { 0 })
            TempC     = $(if ($null -ne $script:lhm.GpuTemp)      { $script:lhm.GpuTemp }      else { 0 })
            PowerW    = $(if ($null -ne $script:lhm.GpuPower)     { $script:lhm.GpuPower }     else { 0 })
            HotSpot   = $script:lhm.GpuHotSpot
            MemJunc   = $script:lhm.GpuMemJunc
            Voltage   = $script:lhm.GpuVoltage
            ClockCore = $script:lhm.GpuClockCore
            ClockMem  = $script:lhm.GpuClockMem
        }
    }
    # nvidia-smi fallback
    if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
        try {
            $out = & nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw --format=csv,noheader,nounits 2>$null
            if ($out) {
                $p = $out.Split(',') | ForEach-Object { $_.Trim() }
                if ($p.Count -ge 6) {
                    return @{ Name=$p[0]; UsagePct=[double]$p[1]; VramUsed=[double]$p[2]; VramTotal=[double]$p[3]; TempC=[double]$p[4]; PowerW=[double]$p[5]; HotSpot=$null; MemJunc=$null; Voltage=$null; ClockCore=$null; ClockMem=$null }
                }
            }
        } catch { }
    }
    # Basic WMI fallback
    try {
        $g = Get-CimInstance Win32_VideoController -ErrorAction Stop | Select-Object -First 1
        if ($g) {
            $vram = if ($g.AdapterRAM) { [Math]::Round([double]$g.AdapterRAM/1MB,0) } else { 0 }
            return @{ Name=$g.Name; UsagePct=0; VramUsed=0; VramTotal=$vram; TempC=0; PowerW=0; HotSpot=$null; MemJunc=$null; Voltage=$null; ClockCore=$null; ClockMem=$null }
        }
    } catch { }
    return $null
}

function Get-SensorData {
    if ($script:lhmAvailable) {
        return @{ Temps=$script:lhm.Temps; Voltages=$script:lhm.Voltages; Fans=$script:lhm.Fans; Powers=$script:lhm.Powers }
    }
    $temps = @{}; $volts = @{}
    foreach ($ns in @('root\LibreHardwareMonitor','root\OpenHardwareMonitor')) {
        try {
            $s = Get-CimInstance -Namespace $ns -ClassName Sensor -ErrorAction Stop
            foreach ($item in $s) {
                $lbl = "$($item.Parent)/$($item.Name)"
                if ($item.SensorType -eq 'Temperature' -and $null -ne $item.Value) {
                    $temps[$lbl] = [Math]::Round([double]$item.Value, 1)
                }
                if ($item.SensorType -eq 'Voltage' -and $null -ne $item.Value) {
                    $vv = [double]$item.Value
                    if ($vv -gt 0 -and $vv -lt 20) { $volts[$lbl] = [Math]::Round($vv,3) }
                }
            }
            break
        } catch { continue }
    }
    return @{ Temps=$temps; Voltages=$volts; Fans=@{}; Powers=@{} }
}

function Get-Uptime {
    try {
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
        $sp = (Get-Date) - $os.LastBootUpTime
        $d=[int]$sp.TotalDays; $h=$sp.Hours; $m=$sp.Minutes
        if ($d -gt 0) { return "${d}d ${h}h ${m}m" }
        return "${h}h ${m}m"
    } catch { return "N/A" }
}

function TempColor([double]$T) {
    if ($T -gt 85) { return "91" }
    elseif ($T -gt 70) { return "93" }
    elseif ($T -gt 50) { return "33" }
    else { return "32" }
}

# ── Network tracking ──────────────────────────────────────────────────────────

$script:netLastBytes = $null
$script:netLastTime  = $null

function Get-NetworkInfo {
    $now = [DateTime]::UtcNow
    $totalRecv = 0L; $totalSent = 0L
    try {
        foreach ($nic in [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
            if ($nic.OperationalStatus -ne 'Up' -or $nic.NetworkInterfaceType -eq 'Loopback') { continue }
            $st = $nic.GetIPv4Statistics()
            $totalRecv += $st.BytesReceived; $totalSent += $st.BytesSent
        }
    } catch { }
    $downBps = 0.0; $upBps = 0.0
    if ($null -ne $script:netLastBytes) {
        $elapsed = ($now - $script:netLastTime).TotalSeconds
        if ($elapsed -gt 0) {
            $downBps = ($totalRecv - $script:netLastBytes[0]) / $elapsed
            $upBps   = ($totalSent - $script:netLastBytes[1]) / $elapsed
        }
    }
    $script:netLastBytes = @($totalRecv, $totalSent)
    $script:netLastTime  = $now
    return @{ DownBps=[Math]::Max(0,$downBps); UpBps=[Math]::Max(0,$upBps); TotalDown=$totalRecv; TotalUp=$totalSent }
}

function Format-Speed([double]$Bps) {
    if ($Bps -ge 1MB) { return "$([Math]::Round($Bps/1MB,1)) MiB/s" }
    if ($Bps -ge 1KB) { return "$([Math]::Round($Bps/1KB,1)) KiB/s" }
    return "$([Math]::Round($Bps,0)) B/s"
}

function Format-Bytes([double]$B) {
    if ($B -ge 1GB) { return "$([Math]::Round($B/1GB,1)) GiB" }
    if ($B -ge 1MB) { return "$([Math]::Round($B/1MB,1)) MiB" }
    if ($B -ge 1KB) { return "$([Math]::Round($B/1KB,1)) KiB" }
    return "$([Math]::Round($B,0)) B"
}

# ── Process tracking ─────────────────────────────────────────────────────────

$script:prevProcSnap = @{}
$script:prevProcTime = $null

function Get-TopProcesses {
    try {
        $allP = Get-Process -ErrorAction Stop | Where-Object { $_.Id -gt 4 -and $_.WorkingSet64 -gt 0 }
        $now = [DateTime]::UtcNow
        $nCores = [Environment]::ProcessorCount
        $items = @()
        foreach ($p in $allP) {
            $cpuPct = 0.0
            try {
                $cpuMs = $p.TotalProcessorTime.TotalMilliseconds
                if ($null -ne $script:prevProcTime -and $script:prevProcSnap.ContainsKey($p.Id)) {
                    $dt = ($now - $script:prevProcTime).TotalMilliseconds
                    if ($dt -gt 0) { $cpuPct = [Math]::Min(100, [Math]::Max(0, (($cpuMs - $script:prevProcSnap[$p.Id]) / $dt / $nCores) * 100)) }
                }
                $script:prevProcSnap[$p.Id] = $cpuMs
            } catch { }
            $items += @{ Name=$p.ProcessName; Pid=$p.Id; CpuPct=[Math]::Round($cpuPct,1); RamMB=[Math]::Round($p.WorkingSet64/1MB,0) }
        }
        $script:prevProcTime = $now
        return @($items | Sort-Object { $_.CpuPct } -Descending | Select-Object -First 5)
    } catch { return @() }
}

# ── Security/ops collectors ──────────────────────────────────────────────────

function Get-TcpEstablishedCount {
    try {
        return @(Get-NetTCPConnection -State Established -ErrorAction Stop).Count
    } catch {
        # Fallback to netstat
        try {
            $lines = netstat -an 2>$null | Select-String -Pattern "ESTABLISHED"
            return @($lines).Count
        } catch { return 0 }
    }
}

function Get-ListeningPorts {
    param([int]$N = 8)
    $rows = [System.Collections.Generic.List[hashtable]]::new()
    try {
        $conns = Get-NetTCPConnection -State Listen -ErrorAction Stop | Select-Object -First 32
        $seen = @{}
        foreach ($c in $conns) {
            $port = $c.LocalPort
            if ($seen.ContainsKey("tcp:$port")) { continue }
            $seen["tcp:$port"] = $true
            $procName = "?"
            try {
                $proc = Get-Process -Id $c.OwningProcess -ErrorAction Stop
                $procName = $proc.ProcessName
            } catch { }
            $rows.Add(@{ Proto='tcp'; Port=$port; Process=$procName; Pid=$c.OwningProcess })
            if ($rows.Count -ge $N) { break }
        }
    } catch { }
    if ($rows.Count -lt $N) {
        try {
            $udps = Get-NetUDPEndpoint -ErrorAction Stop | Select-Object -First 32
            foreach ($u in $udps) {
                $port = $u.LocalPort
                if ($rows | Where-Object { $_.Port -eq $port -and $_.Proto -eq 'udp' }) { continue }
                $procName = "?"
                try {
                    $proc = Get-Process -Id $u.OwningProcess -ErrorAction Stop
                    $procName = $proc.ProcessName
                } catch { }
                $rows.Add(@{ Proto='udp'; Port=$port; Process=$procName; Pid=$u.OwningProcess })
                if ($rows.Count -ge $N) { break }
            }
        } catch { }
    }
    return @($rows)
}

$tcpHist = [System.Collections.Generic.List[double]]::new()

# ── Cache slow data ──────────────────────────────────────────────────────────

$cpuNameCache = Get-CpuName
$tickCount = 0

# ── Main render ──────────────────────────────────────────────────────────────

function Build-Screen {
    $script:tickCount++

    # Terminal size
    try {
        $tw = [Console]::WindowWidth
        $th = [Console]::WindowHeight
    } catch {
        $tw = 0; $th = 0
    }
    if ($tw -lt 60) { $tw = 120 }
    if ($th -lt 20) { $th = 40 }

    # Refresh LHM sensors (single call updates everything)
    Update-Lhm

    # Collect data
    $cpu     = Get-CpuPercent
    $ram     = Get-RamInfo
    $disks   = Get-DiskInfo
    $gpu     = Get-GpuInfo
    $sensors = Get-SensorData
    $uptime  = Get-Uptime

    Push-Hist $cpuHist $cpu
    Push-Hist $ramHist $ram.Percent

    $gpuPct = if ($gpu) { $gpu.UsagePct } else { 0 }
    Push-Hist $gpuHist $gpuPct

    # Best CPU temp (LHM package temp > sensor scan > fallback)
    $cpuTemp = $script:lhm.CpuPkgTemp
    if ($null -eq $cpuTemp) { $cpuTemp = $script:lhm.CpuMaxTemp }
    if ($null -eq $cpuTemp) {
        foreach ($k in $sensors.Temps.Keys) {
            if ($k.ToLower() -match 'cpu|package|tctl|core|die') { $cpuTemp = $sensors.Temps[$k]; break }
        }
    }
    Push-Hist $cpuTempHist $(if ($null -ne $cpuTemp) { $cpuTemp } else { 0.0 })

    $gpuTempVal = if ($gpu) { $gpu.TempC } else { 0.0 }
    Push-Hist $gpuTempHist $gpuTempVal

    $net     = Get-NetworkInfo
    $topProc = Get-TopProcesses
    Push-Hist $netDownHist $net.DownBps
    Push-Hist $netUpHist $net.UpBps

    # Layout
    $leftW  = [int]([Math]::Floor($tw * 0.55))
    $rightW = $tw - $leftW - 1
    if ($leftW -lt 40) { $leftW = 40 }
    if ($rightW -lt 30) { $rightW = 30 }

    $graphW = $leftW - 4
    $graphH = 4

    $buf = [System.Text.StringBuilder]::new(10000)
    # Cursor home embedded in frame for flicker-free atomic write
    $null = $buf.Append("$ESC[H")

    # ── Header ──
    $ts = Get-Date -Format "HH:mm:ss"
    $lhmTag = if ($script:lhmAvailable) { C 'LHM' $script:T.tag } else { C 'WMI' $script:T.dim }
    $header = " $(C 'WIN MONITOR' $script:T.header) $($H * 2) $lhmTag $($H * 2) $(C $ts '97') $($H * 2) $(C "up $uptime" $script:T.dim) $($H * 2) $(C "$cpuNameCache" $script:T.dim)"
    $null = $buf.AppendLine($header)

    # ── Status lights row ──
    $tcpEst = Get-TcpEstablishedCount
    Push-Hist $tcpHist $tcpEst
    function _Light([string]$Label, [double]$Value, [double]$Warn, [double]$Crit) {
        $clr = if ($Value -ge $Crit) { $script:T.bad } elseif ($Value -ge $Warn) { $script:T.warn } else { $script:T.good }
        return "$(C ([string][char]0x25CF) $clr) $Label"
    }
    $cpuTempForLight = if ($null -ne $cpuTemp) { [double]$cpuTemp } else { 0.0 }
    $gpuPctForLight  = if ($gpu)               { [double]$gpu.UsagePct } else { 0.0 }
    $diskBusiest = 0.0
    foreach ($d in $disks) { if ($d.Pct -gt $diskBusiest) { $diskBusiest = [double]$d.Pct } }
    $netMiB = ($net.DownBps + $net.UpBps) / 1MB
    $lights = @(
        (_Light 'CPU'  $cpu                 60 85),
        (_Light 'RAM'  $ram.Percent         70 90),
        (_Light 'DISK' $diskBusiest         80 95),
        (_Light 'TEMP' $cpuTempForLight     70 85),
        (_Light 'GPU'  $gpuPctForLight      60 85),
        (_Light 'NET'  $netMiB              50 200),
        (_Light 'CONN' $tcpEst              200 1000)
    ) -join '   '
    $null = $buf.AppendLine(" $lights")

    $leftLines  = [System.Collections.Generic.List[string]]::new()
    $rightLines = [System.Collections.Generic.List[string]]::new()

    # ═══════════════════ LEFT COLUMN ═══════════════════

    # ── CPU box ──
    $cpuColor = if ($cpu -gt 80) { "91" } elseif ($cpu -gt 50) { "93" } else { "32" }
    $cpuLabel = "CPU $([Math]::Round($cpu,0))%"
    if ($script:lhm.CpuPower -gt 0) { $cpuLabel += "  $($script:lhm.CpuPower)W" }
    if ($null -ne $script:lhm.CpuClock) { $cpuLabel += "  $($script:lhm.CpuClock)MHz" }
    $leftLines.Add((BoxTop $leftW $cpuLabel $cpuColor))
    $bar = ProgressBar $cpu ($leftW - 6) $cpuColor "90"
    $leftLines.Add((BoxLine " $bar " $leftW))

    $graph = BrailleGraph $cpuHist $graphW $graphH 100 $script:T.cpu
    foreach ($row in $graph) { $leftLines.Add((BoxLine " $row" $leftW)) }

    # Auto-scaled zoom for CPU too
    if ($cpuHist.Count -gt 3) {
        $cArr = $cpuHist.ToArray()
        $cMin = [double]$cArr[0]; $cMax = [double]$cArr[0]
        foreach ($cv in $cArr) { if ([double]$cv -lt $cMin) { $cMin = [double]$cv }; if ([double]$cv -gt $cMax) { $cMax = [double]$cv } }
        $cRange = $cMax - $cMin
        if ($cRange -lt 10) { $cMin = [Math]::Max(0, $cMin - 5); $cMax = [Math]::Min(100, $cMax + 5); $cRange = $cMax - $cMin }
        if ($cRange -gt 0.5) {
            $cpuScaled = [System.Collections.Generic.List[double]]::new()
            foreach ($cv in $cArr) { $cpuScaled.Add([double]$cv - $cMin) }
            $zg = BrailleGraph $cpuScaled $graphW 2 $cRange "32"
            $zl = " $(C "[$(C "$([Math]::Round($cMin,0))%" '90')-$(C "$([Math]::Round($cMax,0))%" '90') zoom]" '90')"
            $leftLines.Add((BoxLine $zl $leftW))
            foreach ($row in $zg) { $leftLines.Add((BoxLine " $row" $leftW)) }
        }
    }

    # Per-core/thread compact
    $cores = Get-CpuCores
    if ($cores.Count -gt 0) {
        $lineChars = 0
        $cLines = [System.Collections.Generic.List[string]]::new()
        $cStr = ""
        $i = 0
        foreach ($c in $cores) {
            $cc = if ($c -gt 80) { "91" } elseif ($c -gt 50) { "93" } else { "32" }
            $piece = " $(C "T$i" '90'):$(C "$([Math]::Round($c,0))%" $cc)"
            $visLen = "T${i}:$([Math]::Round($c,0))%".Length + 1
            if (($lineChars + $visLen) -gt ($leftW - 4) -and $cStr.Length -gt 0) {
                $cLines.Add($cStr)
                $cStr = $piece; $lineChars = $visLen
            } else {
                $cStr += $piece; $lineChars += $visLen
            }
            $i++
        }
        if ($cStr.Length -gt 0) { $cLines.Add($cStr) }
        foreach ($cl in $cLines) { $leftLines.Add((BoxLine $cl $leftW)) }
    }
    $leftLines.Add((BoxBot $leftW))

    # ── RAM box ──
    $ramColor = if ($ram.Percent -gt 80) { "91" } elseif ($ram.Percent -gt 60) { "93" } else { "36" }
    $ramLabel = "RAM $($ram.Percent)%  $($ram.UsedGB)/$($ram.TotalGB) GiB"
    $leftLines.Add((BoxTop $leftW $ramLabel $ramColor))
    $rbar = ProgressBar $ram.Percent ($leftW - 6) $ramColor "90"
    $leftLines.Add((BoxLine " $rbar " $leftW))

    $ramGraph = BrailleGraph $ramHist $graphW $graphH 100 $script:T.ram
    foreach ($row in $ramGraph) { $leftLines.Add((BoxLine " $row" $leftW)) }

    # Also auto-scaled zoomed view showing small variations
    if ($ramHist.Count -gt 3) {
        $rArr = $ramHist.ToArray()
        $rMin = [double]$rArr[0]; $rMax = [double]$rArr[0]
        foreach ($rv in $rArr) { if ([double]$rv -lt $rMin) { $rMin = [double]$rv }; if ([double]$rv -gt $rMax) { $rMax = [double]$rv } }
        $rRange = $rMax - $rMin
        if ($rRange -lt 10) { $rMin = [Math]::Max(0, $rMin - 5); $rMax = [Math]::Min(100, $rMax + 5); $rRange = $rMax - $rMin }
        if ($rRange -gt 0.5) {
            $ramScaled = [System.Collections.Generic.List[double]]::new()
            foreach ($rv in $rArr) { $ramScaled.Add([double]$rv - $rMin) }
            $zGraph = BrailleGraph $ramScaled $graphW 2 $rRange "36"
            $zLabel = " $(C "[$(C "$([Math]::Round($rMin,0))%" '90')-$(C "$([Math]::Round($rMax,0))%" '90') zoom]" '90')"
            $leftLines.Add((BoxLine $zLabel $leftW))
            foreach ($row in $zGraph) { $leftLines.Add((BoxLine " $row" $leftW)) }
        }
    }
    $leftLines.Add((BoxBot $leftW))

    # ── Storage box ──
    $leftLines.Add((BoxTop $leftW "STORAGE" "35"))
    foreach ($d in $disks) {
        $dColor = if ($d.Percent -gt 90) { "91" } elseif ($d.Percent -gt 75) { "93" } else { "35" }
        $dbar = ProgressBar $d.Percent 20 $dColor "90"
        $dLine = " $(C $d.Drive '1;37') $dbar $(C "$($d.Percent)%" $dColor) $($d.UsedGB)/$($d.TotalGB)G"
        $leftLines.Add((BoxLine $dLine $leftW))
    }
    $leftLines.Add((BoxBot $leftW))

    # ── Top Processes box ──
    $leftLines.Add((BoxTop $leftW "PROCESSES" "97"))
    $pHdr = " $(C (PadRight 'Name' 22) '1;37')$(C (PadRight 'PID' 8) '1;37')$(C (PadRight 'CPU%' 8) '1;37')$(C 'RAM' '1;37')"
    $leftLines.Add((BoxLine $pHdr $leftW))
    if ($topProc.Count -gt 0) {
        foreach ($tp in $topProc) {
            $pn = if ($tp.Name.Length -gt 20) { $tp.Name.Substring(0,20) } else { $tp.Name }
            $cpC = if ($tp.CpuPct -gt 50) { '91' } elseif ($tp.CpuPct -gt 20) { '93' } else { '32' }
            $pLine = " $(PadRight $pn 22)$(PadRight "$($tp.Pid)" 8)$(C (PadRight "$($tp.CpuPct)%" 8) $cpC)$(C "$($tp.RamMB) MB" '36')"
            $leftLines.Add((BoxLine $pLine $leftW))
        }
    } else {
        $leftLines.Add((BoxLine " $(C 'Collecting...' '90')" $leftW))
    }
    $leftLines.Add((BoxBot $leftW))

    # ═══════════════════ RIGHT COLUMN ═══════════════════

    $rGraphW = $rightW - 4
    $rGraphH = 3

    # ── GPU box ──
    if ($gpu) {
        $gColor = if ($gpu.UsagePct -gt 80) { "91" } elseif ($gpu.UsagePct -gt 50) { "93" } else { "93" }
        $rightLines.Add((BoxTop $rightW "GPU $($gpu.UsagePct)%" $gColor))
        $rightLines.Add((BoxLine " $(C $gpu.Name '97')" $rightW))

        $gbar = ProgressBar $gpu.UsagePct ($rightW - 6) $gColor "90"
        $rightLines.Add((BoxLine " $gbar " $rightW))

        $gGraph = BrailleGraph $gpuHist $rGraphW $rGraphH 100 $script:T.gpu
        foreach ($row in $gGraph) { $rightLines.Add((BoxLine " $row" $rightW)) }

        # VRAM
        $vramPct = if ($gpu.VramTotal -gt 0) { ($gpu.VramUsed/$gpu.VramTotal)*100 } else { 0 }
        $vbar = ProgressBar $vramPct 15 "96" "90"
        $rightLines.Add((BoxLine " VRAM $vbar $([Math]::Round($gpu.VramUsed,0))/$([Math]::Round($gpu.VramTotal,0))M" $rightW))

        # Temp + Power + Clocks in one dense line
        $gpuInfo = ""
        $tColor = TempColor $gpu.TempC
        $gpuInfo += " $(C "$($gpu.TempC)$([string][char]0xB0)C" $tColor)"
        if ($gpu.PowerW -gt 0) { $gpuInfo += "  $(C "$($gpu.PowerW)W" '97')" }
        if ($null -ne $gpu.ClockCore) { $gpuInfo += "  $(C "$($gpu.ClockCore)MHz" '90')" }
        if ($null -ne $gpu.Voltage)   { $gpuInfo += "  $(C "$($gpu.Voltage)V" '33')" }
        $rightLines.Add((BoxLine $gpuInfo $rightW))

        $rightLines.Add((BoxBot $rightW))
    } else {
        $rightLines.Add((BoxTop $rightW "GPU" "93"))
        $rightLines.Add((BoxLine " $(C 'No discrete GPU detected' '90')" $rightW))
        $rightLines.Add((BoxBot $rightW))
    }

    # ── Network box ──
    $rightLines.Add((BoxTop $rightW "NETWORK" "34"))
    $rightLines.Add((BoxLine " $(C ([string][char]0x25BC) $script:T.net_down) Down: $(C (Format-Speed $net.DownBps) $script:T.net_down)  $(C ([string][char]0x25B2) $script:T.net_up) Up: $(C (Format-Speed $net.UpBps) $script:T.net_up)" $rightW))
    # TCP established count + tiny ASCII sparkline
    $tcpMax = 10.0
    foreach ($v in $tcpHist) { if ($v -gt $tcpMax) { $tcpMax = $v } }
    $tcpSparkChars = ' .:-=+*#%@'
    $tcpSparkW = [Math]::Max(8, $rightW - 24)
    $tcpArr = $tcpHist.ToArray()
    if ($tcpArr.Length -gt $tcpSparkW) { $tcpArr = $tcpArr[($tcpArr.Length - $tcpSparkW)..($tcpArr.Length - 1)] }
    $tcpSb = [System.Text.StringBuilder]::new()
    foreach ($v in $tcpArr) {
        $norm = if ($tcpMax -gt 0) { [Math]::Max(0.0, [Math]::Min([double]$v / $tcpMax, 1.0)) } else { 0.0 }
        $idx = [int]($norm * ($tcpSparkChars.Length - 1))
        $null = $tcpSb.Append($tcpSparkChars[$idx])
    }
    $rightLines.Add((BoxLine " $(C 'TCP est' $script:T.label): $(C "$tcpEst" $script:T.gpu) $(C $tcpSb.ToString() $script:T.gpu)" $rightW))
    $nMax = 1024.0
    foreach ($nv in $netDownHist) { if ($nv -gt $nMax) { $nMax = $nv } }
    foreach ($nv in $netUpHist)   { if ($nv -gt $nMax) { $nMax = $nv } }
    $nMax *= 1.1
    $ndg = BrailleGraph $netDownHist $rGraphW 2 $nMax $script:T.net_down
    foreach ($row in $ndg) { $rightLines.Add((BoxLine " $row" $rightW)) }
    $rightLines.Add((BoxMid $rightW))
    $nug = BrailleGraph $netUpHist $rGraphW 2 $nMax $script:T.net_up
    foreach ($row in $nug) { $rightLines.Add((BoxLine " $row" $rightW)) }
    $rightLines.Add((BoxLine " Total: $(C ([string][char]0x25BC) '32')$(Format-Bytes $net.TotalDown)  $(C ([string][char]0x25B2) '31')$(Format-Bytes $net.TotalUp)" $rightW))
    $rightLines.Add((BoxBot $rightW))

    # ── Temperatures box ──
    $rightLines.Add((BoxTop $rightW "TEMPERATURES" "31"))

    if ($null -ne $cpuTemp) {
        $tc = TempColor $cpuTemp
        $cpuTL = " $(C 'CPU Package' '97') $(C "$cpuTemp$([string][char]0xB0)C" $tc)"
        $rightLines.Add((BoxLine $cpuTL $rightW))
    }
    if ($gpu -and $gpu.TempC -gt 0) {
        $gc = TempColor $gpu.TempC
        $gpuTL = " $(C 'GPU Core' '97')    $(C "$($gpu.TempC)$([string][char]0xB0)C" $gc)"
        if ($null -ne $gpu.HotSpot)  { $hc = TempColor $gpu.HotSpot;  $gpuTL += "  $(C 'HS' '90'):$(C "$($gpu.HotSpot)$([string][char]0xB0)" $hc)" }
        if ($null -ne $gpu.MemJunc)  { $mc = TempColor $gpu.MemJunc;  $gpuTL += "  $(C 'MJ' '90'):$(C "$($gpu.MemJunc)$([string][char]0xB0)" $mc)" }
        $rightLines.Add((BoxLine $gpuTL $rightW))
    }

    # Extra temp sensors (skip already-shown CPU/GPU core)
    $shownSensors = 0
    foreach ($k in ($sensors.Temps.Keys | Sort-Object)) {
        if ($k -match 'GPU Core$|Package$|CPU Total') { continue }
        $sv = $sensors.Temps[$k]
        $sc = TempColor $sv
        $maxLbl = $rightW - 15
        $sl = if ($k.Length -gt $maxLbl) { $k.Substring($k.Length - $maxLbl) } else { $k }
        $rightLines.Add((BoxLine " $(PadRight $sl ($rightW-12))$(C "$sv$([string][char]0xB0)C" $sc)" $rightW))
        $shownSensors++
        if ($shownSensors -ge 3) { break }
    }

    if ($null -eq $cpuTemp -and $shownSensors -eq 0 -and (-not $gpu)) {
        $rightLines.Add((BoxLine " $(C 'No sensor data (need Admin or LHM)' '90')" $rightW))
    }
    $rightLines.Add((BoxBot $rightW))

    # ── Voltages box ──
    $rightLines.Add((BoxTop $rightW "VOLTAGES" "33"))
    if ($sensors.Voltages.Count -gt 0) {
        $vc = 0
        foreach ($k in ($sensors.Voltages.Keys | Sort-Object)) {
            $vv = $sensors.Voltages[$k]
            $maxLbl = $rightW - 14
            $vl = if ($k.Length -gt $maxLbl) { $k.Substring($k.Length - $maxLbl) } else { $k }
            $rightLines.Add((BoxLine " $(PadRight $vl ($rightW-12))$(C "$($vv)V" '33')" $rightW))
            $vc++
            if ($vc -ge 3) { break }
        }
    } else {
        $rightLines.Add((BoxLine " $(C 'N/A' '90')" $rightW))
    }
    $rightLines.Add((BoxBot $rightW))

    # ── Power box (only if data available) ──
    if ($sensors.Powers.Count -gt 0) {
        $rightLines.Add((BoxTop $rightW "POWER" "95"))
        $pc = 0
        foreach ($k in ($sensors.Powers.Keys | Sort-Object)) {
            $pv = $sensors.Powers[$k]
            $maxLbl = $rightW - 14
            $pl = if ($k.Length -gt $maxLbl) { $k.Substring($k.Length - $maxLbl) } else { $k }
            $rightLines.Add((BoxLine " $(PadRight $pl ($rightW-12))$(C "$($pv)W" '95')" $rightW))
            $pc++
            if ($pc -ge 3) { break }
        }
        $rightLines.Add((BoxBot $rightW))
    }

    # ── Battery box (laptops only; WMI is fast and admin-free) ──
    try {
        $bat = Get-CimInstance Win32_Battery -ErrorAction Stop | Select-Object -First 1
    } catch { $bat = $null }
    if ($bat) {
        $rightLines.Add((BoxTop $rightW "BATTERY" $script:T.battery))
        $batPct = [int]$bat.EstimatedChargeRemaining
        $batStatusMap = @{ 1='Discharging'; 2='AC'; 3='Full'; 4='Low'; 5='Critical'; 6='Charging'; 7='Charging+High'; 8='Charging+Low'; 9='Charging+Critical'; 10='Undefined'; 11='Partial' }
        $batStatusName = $batStatusMap[[int]$bat.BatteryStatus]
        if (-not $batStatusName) { $batStatusName = "Status=$($bat.BatteryStatus)" }
        if ($batPct -lt 20)      { $batClr = $script:T.bad }
        elseif ($batPct -lt 50)  { $batClr = $script:T.warn }
        else                     { $batClr = $script:T.battery }
        $batBar = ProgressBar $batPct ($rightW - 12) $batClr $script:T.dim
        $rightLines.Add((BoxLine " $batBar $(C "$batPct%" $batClr)" $rightW))
        $rightLines.Add((BoxLine " $(C $batStatusName $script:T.dim)" $rightW))
        $rightLines.Add((BoxBot $rightW))
    }

    # ── Listening Ports box (security panel) ──
    $listeners = Get-ListeningPorts -N 6
    if ($listeners.Count -gt 0) {
        $rightLines.Add((BoxTop $rightW "LISTENING PORTS" $script:T.label))
        $portHdr = " $(C (PadRight 'PROTO' 6) $script:T.dim)$(C (PadRight 'PORT' 8) $script:T.dim)$(C (PadRight 'PROCESS' ($rightW - 22)) $script:T.dim)$(C 'PID' $script:T.dim)"
        $rightLines.Add((BoxLine $portHdr $rightW))
        $sensitivePorts = @('22','23','3389','5900','445','139','21')
        foreach ($lp in $listeners) {
            $portStr = "$($lp.Port)"
            $clr = if ($sensitivePorts -contains $portStr) { $script:T.bad } else { $script:T.good }
            $procName = "$($lp.Process)"
            if ($procName.Length -gt ($rightW - 24)) { $procName = $procName.Substring(0, $rightW - 24) }
            $line = " $(C (PadRight $lp.Proto 6) $script:T.dim)$(C (PadRight $portStr 8) $clr)$(PadRight $procName ($rightW - 22))$(C "$($lp.Pid)" $script:T.dim)"
            $rightLines.Add((BoxLine $line $rightW))
        }
        $rightLines.Add((BoxBot $rightW))
    }

    # ═══════════════════ MERGE LEFT + RIGHT ═══════════════════

    $maxLines = [Math]::Max($leftLines.Count, $rightLines.Count)
    while ($leftLines.Count -lt $maxLines)  { $leftLines.Add((' ' * $leftW)) }
    while ($rightLines.Count -lt $maxLines) { $rightLines.Add((' ' * $rightW)) }

    for ($i = 0; $i -lt $maxLines; $i++) {
        $null = $buf.AppendLine("$($leftLines[$i]) $($rightLines[$i])")
    }

    # Footer
    $src = if ($script:lhmAvailable) { "LibreHardwareMonitor" } else { "WMI + nvidia-smi" }
    $null = $buf.AppendLine(" $(C 'Ctrl+C to quit' $script:T.dim)  $(C "$($H)$($H)$($H)" $script:T.dim)  $(C "Source: $src" $script:T.dim)  $(C "[theme: $Theme]" $script:T.dim)")

    $null = $buf.Append("$ESC[J")

    # Post-process: add ESC[K (erase-to-end-of-line) before every newline
    # This ensures no residual characters bleed through from previous frames
    $result = $buf.ToString() -replace "`r?`n", "$ESC[K`n"
    return $result
}

# ── Main loop ────────────────────────────────────────────────────────────────

# Enable Virtual Terminal Processing explicitly (needed for some terminals)
try {
    Add-Type -MemberDefinition @'
[DllImport("kernel32.dll")] public static extern IntPtr GetStdHandle(int h);
[DllImport("kernel32.dll")] public static extern bool GetConsoleMode(IntPtr h, out uint m);
[DllImport("kernel32.dll")] public static extern bool SetConsoleMode(IntPtr h, uint m);
'@ -Name NativeMethods -Namespace Win32 -ErrorAction Stop
    $hOut = [Win32.NativeMethods]::GetStdHandle(-11)
    $mode = 0
    $null = [Win32.NativeMethods]::GetConsoleMode($hOut, [ref]$mode)
    $null = [Win32.NativeMethods]::SetConsoleMode($hOut, $mode -bor 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
} catch { }

# Prepare raw stdout stream for atomic writes (avoids chunked [Console]::Write)
$stdOut = [Console]::OpenStandardOutput()

# Switch to alternative screen buffer (like btop/htop) — clean slate, no scroll
$initSeq = "$ESC[?1049h$ESC[?25l$ESC[2J"
$initBytes = [System.Text.Encoding]::UTF8.GetBytes($initSeq)
$stdOut.Write($initBytes, 0, $initBytes.Length)
$stdOut.Flush()

try {
    while ($true) {
        $frame = Build-Screen
        # Single atomic write via raw stream — no intermediate rendering
        $frameBytes = [System.Text.Encoding]::UTF8.GetBytes($frame)
        $stdOut.Write($frameBytes, 0, $frameBytes.Length)
        $stdOut.Flush()
        Start-Sleep -Milliseconds ([int]([Math]::Max(200, $Interval * 1000)))
    }
} finally {
    $exitSeq = "$ESC[?25h$ESC[?1049l"
    $exitBytes = [System.Text.Encoding]::UTF8.GetBytes($exitSeq)
    $stdOut.Write($exitBytes, 0, $exitBytes.Length)
    $stdOut.Flush()
    $stdOut.Dispose()
    if ($script:lhmComputer) {
        try { $script:lhmComputer.Close() } catch { }
    }
}
