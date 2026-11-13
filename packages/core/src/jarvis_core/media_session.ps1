param([ValidateSet('list', 'play', 'pause', 'next', 'previous')][string]$Action)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
$attempted = $false
function Await-Operation($Operation, [Type]$ResultType) {
    $method = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
        $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    $task = $method.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    if (-not $task.Wait(2000)) { throw 'WinRT timeout' }
    return $task.GetAwaiter().GetResult()
}
function Snapshot($Session) {
    $properties = Await-Operation ($Session.TryGetMediaPropertiesAsync()) $script:propertiesType
    $info = $Session.GetPlaybackInfo()
    $timeline = $Session.GetTimelineProperties()
    return @{
        app_id = [string]$Session.SourceAppUserModelId
        title = ([string]$properties.Title).Substring(0, [Math]::Min(160, ([string]$properties.Title).Length))
        state = [string]$info.PlaybackStatus
        position = $timeline.Position.TotalSeconds
        duration = ($timeline.EndTime - $timeline.StartTime).TotalSeconds
    }
}
function Select-TargetSession([object[]]$Sessions, [string]$Target, $Current) {
    if ($Target) {
        $candidates = @($Sessions | Where-Object { [string]::Equals($_.SourceAppUserModelId, $Target, [StringComparison]::OrdinalIgnoreCase) })
    } elseif ($Sessions.Count -eq 1) {
        $candidates = $Sessions
    } else {
        $candidates = @()
        if ($null -ne $Current) {
            $candidates = @($Sessions | Where-Object { $_.SourceAppUserModelId -eq $Current.SourceAppUserModelId })
        }
    }
    if ($candidates.Count -ne 1) {
        if ($Sessions.Count -eq 0 -or ($Target -and $candidates.Count -eq 0)) { throw 'missing' }
        throw 'ambiguous'
    }
    return $candidates[0]
}
function Reply($Value) { $Value | ConvertTo-Json -Depth 6 -Compress | Write-Output }
function Assert-ExpectedCurrent([string]$Actual, [string]$Expected) {
    if ($Actual -cne $Expected) { throw 'Current session changed' }
}
try {
    $inputData = [Console]::In.ReadToEnd() | ConvertFrom-Json
    $target = [string]$inputData.app_id
    if ($target.Length -gt 512) { throw 'Invalid target' }
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $managerType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
    $script:propertiesType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType = WindowsRuntime]
    $manager = Await-Operation ($managerType::RequestAsync()) $managerType
    $sessions = @($manager.GetSessions())
    if ($sessions.Count -gt 32) { throw 'Too many sessions' }
    if ($Action -eq 'list') {
        $items = @($sessions | ForEach-Object { Snapshot $_ })
        $currentSession = $manager.GetCurrentSession()
        $currentId = if ($null -eq $currentSession) { '' } else { [string]$currentSession.SourceAppUserModelId }
        Reply @{ ok = $true; sessions = $items; current_app_id = $currentId }
        exit 0
    }
    if ($null -ne $inputData.PSObject.Properties['expected_current']) {
        $currentSession = $manager.GetCurrentSession()
        $currentId = if ($null -eq $currentSession) { '' } else { [string]$currentSession.SourceAppUserModelId }
        try {
            Assert-ExpectedCurrent $currentId ([string]$inputData.expected_current)
        } catch {
            Reply @{ ok = $false; attempted = $false; reason = 'context_changed' }
            exit 0
        }
    }
    try {
        $session = Select-TargetSession $sessions $target ($manager.GetCurrentSession())
    } catch {
        $reason = if ($_.Exception.Message -in @('missing', 'ambiguous')) { $_.Exception.Message } else { 'unavailable' }
        Reply @{ ok = $false; attempted = $false; reason = $reason }
        exit 0
    }
    $before = Snapshot $session
    $wanted = if ($Action -eq 'play') { 'Playing' } elseif ($Action -eq 'pause') { 'Paused' } else { '' }
    if ($wanted -and $before.state -eq $wanted) {
        Reply @{ ok = $true; accepted = $true; before = $before; after = $before }
        exit 0
    }
    $controls = $session.GetPlaybackInfo().Controls
    $capability = @{ play = 'IsPlayEnabled'; pause = 'IsPauseEnabled'; next = 'IsNextEnabled'; previous = 'IsPreviousEnabled' }[$Action]
    if (-not $controls.$capability) {
        Reply @{ ok = $false; attempted = $false; reason = 'unsupported' }
        exit 0
    }
    $method = @{ play = 'TryPlayAsync'; pause = 'TryPauseAsync'; next = 'TrySkipNextAsync'; previous = 'TrySkipPreviousAsync' }[$Action]
    $attempted = $true
    $accepted = Await-Operation ($session.$method()) ([bool])
    $after = $before
    if ($accepted) {
        $watch = [Diagnostics.Stopwatch]::StartNew()
        do {
            Start-Sleep -Milliseconds 150
            $after = Snapshot $session
            if ($wanted -and $after.state -eq $wanted) { break }
            if (-not $wanted -and $before.title -ne $after.title -and $after.position -le 2) { break }
        } while ($watch.ElapsedMilliseconds -lt 1500)
    }
    Reply @{ ok = $true; accepted = [bool]$accepted; before = $before; after = $after }
} catch {
    Reply @{ ok = $false; attempted = $attempted; reason = 'unavailable' }
}
