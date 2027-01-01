# usuario.ps1 - (camara.yml) registra la camara para este usuario y la usa con varios programas
param($py)
$ErrorActionPreference = 'Continue'; $env:PYTHONUTF8 = '1'; $env:PYTHONPATH = 'C:\prueba'; $env:CAMUI_DATA = 'C:\prueba\datos'
$script:mal = 0
# (las variables vienen del usuario que lo lanza)
$casa = [Environment]::GetFolderPath('UserProfile'); $env:USERPROFILE = $casa; $env:LOCALAPPDATA = "$casa\AppData\Local"; $env:APPDATA = "$casa\AppData\Roaming"
$env:USERNAME = [Environment]::UserName; $env:TEMP = $env:TMP = 'C:\prueba\tmp'; New-Item -ItemType Directory -Force C:\prueba\tmp | Out-Null
[Console]::OutputEncoding = [Text.Encoding]::UTF8
function Di($t) { $t | Out-File C:\prueba\salida.txt -Append -Encoding utf8 }
function Bien($c, $t) { if ($c) { Di "ok    $t" } else { Di "FALLO $t"; $script:mal++ } }
function Haz($que, $con) { $o = & $que @con 2>&1 | ForEach-Object { "$_" } | Out-String; $script:rc = $LASTEXITCODE; Di $o.TrimEnd() }
Di "usuario $env:USERNAME; administrador: $(([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators'))"
foreach ($b in '64', '32') {
  $r = if ($b -eq '64') { 'System32' } else { 'SysWOW64' }
  $p = Start-Process "$env:windir\$r\regsvr32.exe" -ArgumentList '/s', '/n', '/i:user', "C:\prueba\camara\cam-ui-camara$b.dll" -PassThru -Wait
  Bien ($p.ExitCode -eq 0) "registrada la de $b bits, sin ser administrador ($($p.ExitCode))"
}
Di '== sin cam-ui enviando: el cartel'
Haz "C:\prueba\camara\prueba64.exe" @('cam-ui', '1280', '720', 'YUY2', '2', 'C:\prueba\cartel.bin')
Bien ($rc -eq 0) 'da el cartel'
Haz $py @('-c', "import sys; sys.path.insert(0, 'tests'); import win_camara as w; w.mira('cartel.bin', 'cartel.png')")
Di '== enviando'
$e = Start-Process $py -ArgumentList '-u', 'tests\win_camara.py', 'envia', '170' -PassThru -WindowStyle Hidden -RedirectStandardOutput envia.txt -RedirectStandardError envia-err.txt
Start-Sleep 4
foreach ($b in '64', '32') {
  foreach ($f in @('0', '0', '-'), @('1280', '720', 'I420'), @('1280', '720', 'YUY2'), @('1280', '720', 'NV12'), @('1280', '720', 'RGB'), @('640', '480', 'RGB'), @('1920', '1080', 'YUY2')) {
    $o = "C:\prueba\f$b-$($f -join '-').bin"
    Haz "C:\prueba\camara\prueba$b.exe" (@('cam-ui') + $f + @('2', $o))
    Bien ($rc -eq 0) "programa de $b bits: $($f -join ' ')"
    if ($rc -eq 0) { Haz $py @('tests\win_camara.py', 'mira', $o); Bien ($rc -eq 0) 'la imagen es la que se envia' }
  }
}
Di '== dos programas a la vez'
$q = Start-Process 'C:\prueba\camara\prueba64.exe' -ArgumentList 'cam-ui', '1280', '720', 'YUY2', '4', 'C:\prueba\a.bin' -PassThru -WindowStyle Hidden
Haz "C:\prueba\camara\prueba32.exe" @('cam-ui', '640', '360', 'I420', '3', 'C:\prueba\b.bin'); Bien ($rc -eq 0) 'el segundo'
$null = $q.Handle; $q.WaitForExit(20000) | Out-Null; Bien ($q.ExitCode -eq 0) 'el primero'
Di '== OpenCV y ffmpeg'
Haz $py @('-c', "import cv2, time, sys; sys.path.insert(0, 'tests'); import win_camara as w; from pygrabber.dshow_graph import FilterGraph as G; n = G().get_input_devices(); print(n); c = cv2.VideoCapture(n.index('cam-ui'), cv2.CAP_DSHOW); t = time.time(); k = 0`nwhile time.time() - t < 3:`n    g, f = c.read(); k += g`nprint(f.shape, k / 3, 'por segundo'); w.rojo_azul(f[..., ::-1].astype(float), 'cv2')"); Bien ($rc -eq 0) 'OpenCV'
Haz $py @('-c', "import imageio_ffmpeg as i, subprocess as s; r = s.run([i.get_ffmpeg_exe(), '-hide_banner', '-f', 'dshow', '-i', 'video=cam-ui', '-t', '3', '-f', 'null', '-'], capture_output=True, text=True, errors='replace').stderr; print(r[-900:]); assert 'frame=' in r"); Bien ($rc -eq 0) 'ffmpeg'
Di '== navegadores de verdad'
foreach ($n in 'chrome', 'msedge') { Haz $py @('tests\win_camara.py', 'chrome', $n, "navegador-$n.png"); Bien ($rc -eq 0) $n }
Di '== cam-ui se cierra de golpe con un programa mirando'
$q = Start-Process 'C:\prueba\camara\prueba64.exe' -ArgumentList 'cam-ui', '1280', '720', 'YUY2', '8', 'C:\prueba\c.bin' -PassThru -WindowStyle Hidden -RedirectStandardOutput c.txt; $null = $q.Handle
Start-Sleep 3; Stop-Process $e -Force -ErrorAction SilentlyContinue; $q.WaitForExit(30000) | Out-Null; Di (Get-Content c.txt -Raw -Encoding UTF8).TrimEnd(); Bien ($q.ExitCode -eq 0) 'sigue, con el cartel'
Get-Content envia.txt, envia-err.txt -Encoding UTF8 | ForEach-Object { Di "  $_" }
Di '== cam-ui cambia de tamano sin parar, con dos programas mirando'
$e = Start-Process $py -ArgumentList '-u', 'tests\win_camara.py', 'cambia', '16' -PassThru -WindowStyle Hidden -RedirectStandardOutput cambia.txt -RedirectStandardError cambia-err.txt; Start-Sleep 2
$q = Start-Process 'C:\prueba\camara\prueba64.exe' -ArgumentList 'cam-ui', '1280', '720', 'RGB', '5' -PassThru -WindowStyle Hidden -RedirectStandardOutput d.txt; $null = $q.Handle
Haz "C:\prueba\camara\prueba32.exe" @('cam-ui', '640', '480', 'YUY2', '5'); Bien ($rc -eq 0) 'el de 32 bits aguanta'
$q.WaitForExit(20000) | Out-Null; Di (Get-Content d.txt -Raw -Encoding UTF8).TrimEnd(); Bien ($q.ExitCode -eq 0) 'el de 64 bits aguanta'
$e.WaitForExit(20000) | Out-Null; Get-Content cambia.txt, cambia-err.txt -Encoding UTF8 | ForEach-Object { Di "  $_" }
Di '== cam-ui ya no esta instalado: se quita sola'
foreach ($b in '64', '32') { & "$env:windir\System32\reg.exe" add 'HKCU\Software\Classes\CLSID\{504E1109-4355-4BA7-A9E6-A6AE39784789}' /v Programa /d 'C:\prueba\camui.py' /f "/reg:$b" | Out-Null }
Haz "C:\prueba\camara\prueba32.exe" @('cam-ui', '0', '0', '-', '1'); Bien ($rc -eq 0) 'instalado: sale'
Rename-Item C:\prueba\camui.py camui.quitado
Haz "C:\prueba\camara\prueba32.exe" @('cam-ui'); Bien ($rc -eq 1) 'desinstalado: no se abre'
foreach ($b in '64', '32') { Haz "C:\prueba\camara\prueba$b.exe" @('cam-ui'); Bien ($rc -eq 2) "y ya no sale en la lista ($b bits)" }
Rename-Item C:\prueba\camui.quitado camui.py
foreach ($b in '64', '32') { $r = if ($b -eq '64') { 'System32' } else { 'SysWOW64' }; Start-Process "$env:windir\$r\regsvr32.exe" -ArgumentList '/s', '/n', '/i:user', "C:\prueba\camara\cam-ui-camara$b.dll" -Wait }
Di '== quitarla'
foreach ($b in '64', '32') { $r = if ($b -eq '64') { 'System32' } else { 'SysWOW64' }; Start-Process "$env:windir\$r\regsvr32.exe" -ArgumentList '/s', '/u', '/n', '/i:user', "C:\prueba\camara\cam-ui-camara$b.dll" -Wait }
Haz "C:\prueba\camara\prueba64.exe" @('cam-ui'); Bien ($rc -eq 2) 'ya no sale en la lista'
Di "fallos: $script:mal"
