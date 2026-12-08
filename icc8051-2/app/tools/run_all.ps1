# Compile the three test command files with the rebuilt compiler and print the size lines and
# whether the IAR assembler accepts the generated .s51.
$tests = @(@('EW957A', 'mine', 'AF'), @('EW3C22', 'zg_mine', 'zcl_genericapp'), @('EW6C7E', 'e6_mine', 'hal_key'))
$asm = 'C:\Program Files (x86)\IAR Systems\Embedded Workbench 8.0\8051\bin\a8051.exe'
foreach ($t in $tests) {
  $cmd = "$env:LOCALAPPDATA\icctest\$($t[0]).tmp"
  & (Join-Path $PSScriptRoot 'run_cmd.ps1') $cmd $t[1] | Out-Null
  $out = Get-Content (Join-Path $PSScriptRoot "..\ref\$($t[1]).stdout") -Raw
  $sizes = [regex]::Matches($out, '"([^"]*bytes of [^"]*|Errors: [^"]*)\\n"') | ForEach-Object { $_.Groups[1].Value.Trim() }
  $s51 = Join-Path $PSScriptRoot "..\ref\$($t[1])\List\$($t[2]).s51"
  $tmp = Join-Path $env:TEMP 'icc8051_check.r51'
  $p = Start-Process -FilePath $asm -ArgumentList @("`"$s51`"", '-o', "`"$tmp`"", '-S') -NoNewWindow -Wait -PassThru
  "$($t[2]): $($sizes -join ' | ')  [a8051 exit $($p.ExitCode)]"
}
