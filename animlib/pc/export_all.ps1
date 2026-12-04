$ErrorActionPreference='SilentlyContinue'
$ue='C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe'
$out = if ($env:PC_ANIM_LIB) { $env:PC_ANIM_LIB } else { '.\AnimationLibrary' }
$script = "$out\scripts\export_fbx.py"
$env:ANIMLIB_OUT=$out; $env:ANIMLIB_TAG='vault'
$mocap = if ($env:PC_MOCAP_ROOT) { $env:PC_MOCAP_ROOT } else { '.\MocapTraining' }
$proj="$mocap\VaultExport\VaultExport.uproject"
for ($try=0; $try -lt 400; $try++) {
  $st = Get-Content "$out\index\vault.status.json" -Raw | ConvertFrom-Json
  if ($st.finished) { break }
  $p = Start-Process -FilePath $ue -ArgumentList "`"$proj`" -run=pythonscript -script=`"$script`" -unattended -nosplash -nullrdr" -PassThru -WindowStyle Hidden -RedirectStandardOutput "$out\index\run_vault.log"
  $started = Get-Date
  while (-not $p.HasExited) {
    Start-Sleep -Seconds 10
    $last = (Get-Item "$out\index\vault.jsonl").LastWriteTime
    if ((-not $last) -or ($last -lt $started)) { $last = $started.AddSeconds(420) }
    if (((Get-Date) - $last).TotalSeconds -gt 180) { Stop-Process -Id $p.Id -Force; "$(Get-Date -Format s) killed try $try" | Add-Content "$out\index\watchdog.log"; break }
  }
  Start-Sleep -Seconds 3
}
'done' | Set-Content "$out\index\ALL_DONE.txt"
