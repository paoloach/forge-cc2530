param([string]$name, [int]$ctx = 4)
$root = Split-Path $PSScriptRoot
$exe = "$root\target\debug\a8051.exe"
$a = & $exe --dump-ubrof "$root\tests\ref\$name.r51" | % { $_.Substring([Math]::Min(7, $_.Length)) }
$b = & $exe --dump-ubrof "$root\tests\out\$name.r51" | % { $_.Substring([Math]::Min(7, $_.Length)) }
$n = [Math]::Min($a.Count, $b.Count); $i = 0
while ($i -lt $n -and $a[$i] -eq $b[$i]) { $i++ }
"first differing record #$i"
$s = [Math]::Max(0, $i - $ctx)
"--- ref"; $a[$s..([Math]::Min($a.Count - 1, $i + $ctx))] | % { $_.Substring(0, [Math]::Min(200, $_.Length)) }
"--- ours"; $b[$s..([Math]::Min($b.Count - 1, $i + $ctx))] | % { $_.Substring(0, [Math]::Min(200, $_.Length)) }
