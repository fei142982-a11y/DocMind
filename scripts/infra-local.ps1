param(
    [ValidateSet("init", "start", "stop", "status")]
    [string]$Action = "start",
    [string]$PgRoot = "E:\Projects\_tools\pgsql",
    [string]$PgDataDir = "E:\Projects\_tools\pgdata",
    [int]$PgPort = 5432,
    [string]$RedisRoot = "E:\Projects\_tools\redis",
    [int]$RedisPort = 6379
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$initPy = Join-Path $projectRoot "database\init_db.py"
$venvPy = Join-Path $projectRoot "backend\.venv\Scripts\python.exe"
$pgCtl = Join-Path $PgRoot "bin\pg_ctl.exe"
$pgLog = Join-Path (Split-Path $PgDataDir -Parent) "postgres.log"
$redisServer = Join-Path $RedisRoot "redis-server.exe"
$redisCli = Join-Path $RedisRoot "redis-cli.exe"

function Test-TcpPort([string]$HostAddr, [int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($HostAddr, $Port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(300, $false)) {
            $client.EndConnect($iar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Clear-StalePgPid {
    $pidFile = Join-Path $PgDataDir "postmaster.pid"
    if (Test-Path $pidFile) {
        $firstLine = Get-Content $pidFile -TotalCount 1 -ErrorAction SilentlyContinue
        if ($firstLine -match '^\d+$') {
            $proc = Get-Process -Id ([int]$firstLine) -ErrorAction SilentlyContinue
            if (-not $proc) {
                Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

function Start-Postgres {
    if (-not (Test-Path $pgCtl)) { throw "PostgreSQL binary not found: $pgCtl" }
    Clear-StalePgPid
    if (-not (Test-TcpPort "127.0.0.1" $PgPort)) {
        Start-Process -FilePath $pgCtl `
            -ArgumentList "-D", "`"$PgDataDir`"", "-l", "`"$pgLog`"", "-o", "`"-p $PgPort`"", "start" `
            -WindowStyle Hidden
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Milliseconds 250
            if (Test-TcpPort "127.0.0.1" $PgPort) { break }
        }
        if (-not (Test-TcpPort "127.0.0.1" $PgPort)) {
            throw "PostgreSQL failed to start on 127.0.0.1:$PgPort"
        }
    }
    Write-Output "[OK] PostgreSQL 17 running on 127.0.0.1:$PgPort"
}

function Ensure-DocMindDb {
    $pyExe = $null
    if (Test-Path $venvPy) {
        $pyExe = $venvPy
    } elseif (Test-Path "E:\Projects\DataAgent\backend\.venv\Scripts\python.exe") {
        $pyExe = "E:\Projects\DataAgent\backend\.venv\Scripts\python.exe"
    }
    if (-not $pyExe) {
        Write-Warning "Python venv with psycopg not ready yet; run database/init_db.py after venv install."
        return
    }
    & $pyExe $initPy
    if ($LASTEXITCODE -ne 0) { throw "Failed to initialize DocMind database schema." }
}

function Test-RedisAlive {
    if (-not (Test-Path $redisCli)) { return $false }
    if (-not (Test-TcpPort "127.0.0.1" $RedisPort)) { return $false }
    $pong = & $redisCli -h 127.0.0.1 -p $RedisPort ping 2>$null
    return ($LASTEXITCODE -eq 0 -and "$pong".Trim() -eq "PONG")
}

function Start-Redis {
    if (-not (Test-Path $redisServer)) {
        Write-Warning "Redis binary not found at $redisServer (DocMind will fall back to in-memory LRU cache)."
        return
    }
    if (Test-RedisAlive) {
        Write-Output "[OK] Redis already running on 127.0.0.1:$RedisPort"
        return
    }
    Start-Process -FilePath $redisServer `
        -ArgumentList "--bind 127.0.0.1 --port $RedisPort --save `"`" --appendonly no --maxmemory 256mb --maxmemory-policy allkeys-lru" `
        -WorkingDirectory $RedisRoot `
        -WindowStyle Hidden
    for ($i = 0; $i -lt 25; $i++) {
        Start-Sleep -Milliseconds 250
        if (Test-RedisAlive) {
            Write-Output "[OK] Redis running on 127.0.0.1:$RedisPort"
            return
        }
    }
    throw "Redis failed to start on 127.0.0.1:$RedisPort"
}

function Stop-Redis {
    if (Test-RedisAlive) {
        & $redisCli -h 127.0.0.1 -p $RedisPort shutdown nosave 2>$null | Out-Null
        Write-Output "[OK] Redis stopped."
    } else {
        Write-Output "Redis is not running."
    }
}

switch ($Action) {
    "init" {
        Start-Postgres
        Ensure-DocMindDb
        Start-Redis
    }
    "start" {
        Start-Postgres
        Ensure-DocMindDb
        Start-Redis
    }
    "stop" {
        Stop-Redis
        if (Test-TcpPort "127.0.0.1" $PgPort) {
            & $pgCtl -D $PgDataDir stop -m fast
            Write-Output "[OK] PostgreSQL stopped."
        } else {
            Write-Output "PostgreSQL is not running."
        }
    }
    "status" {
        if (Test-TcpPort "127.0.0.1" $PgPort) {
            Write-Output "PostgreSQL 17: RUNNING (127.0.0.1:$PgPort)"
        } else {
            Write-Output "PostgreSQL 17: STOPPED"
        }
        if (Test-RedisAlive) {
            Write-Output "Redis: RUNNING (127.0.0.1:$RedisPort)"
        } else {
            Write-Output "Redis: STOPPED"
        }
    }
}
