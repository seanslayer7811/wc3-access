param([int]$Port = 9301, [string]$Expr, [string]$File, [string]$Method, [string]$Params = '{}')
# Dev tool: evaluates a JavaScript expression in the WC3 menu page over DevTools and prints the
# result, or sends any DevTools method with -Method and -Params (JSON).
$ErrorActionPreference = 'Stop'
if ($File) { $Expr = Get-Content $File -Raw }
$target = (Invoke-RestMethod "http://127.0.0.1:$Port/json" -TimeoutSec 5) | Where-Object type -eq 'page' | Select-Object -First 1
$ws = New-Object System.Net.WebSockets.ClientWebSocket
$ws.ConnectAsync([Uri]$target.webSocketDebuggerUrl, [Threading.CancellationToken]::None).Wait()
if ($Method) { $msg = '{"id":1,"method":"' + $Method + '","params":' + $Params + '}' }
else { $msg = @{ id = 1; method = 'Runtime.evaluate'; params = @{ expression = $Expr; returnByValue = $true; awaitPromise = $true } } | ConvertTo-Json -Depth 5 -Compress }
$bytes = [Text.Encoding]::UTF8.GetBytes($msg)
$ws.SendAsync([ArraySegment[byte]]::new($bytes), 'Text', $true, [Threading.CancellationToken]::None).Wait()
$buf = New-Object byte[] 1048576; $sb = New-Object Text.StringBuilder
while ($true) {
    $sb.Clear() | Out-Null
    do { $r = $ws.ReceiveAsync([ArraySegment[byte]]::new($buf), [Threading.CancellationToken]::None).Result; $sb.Append([Text.Encoding]::UTF8.GetString($buf, 0, $r.Count)) | Out-Null } while (-not $r.EndOfMessage)
    $o = $sb.ToString() | ConvertFrom-Json
    if ($o.id -eq 1) { break }
}
$ws.Dispose()
if ($Method) { $o | ConvertTo-Json -Depth 6 }
elseif ($o.result.exceptionDetails) { "EXCEPTION: " + ($o.result.exceptionDetails | ConvertTo-Json -Depth 6) }
else { $o.result.result.value }
