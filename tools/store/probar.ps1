# probar.ps1 - firma el paquete con un certificado de prueba, lo instala y comprueba que cam-ui vive bien dentro
$ErrorActionPreference = 'Continue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$env:PYTHONUTF8 = '1'
function Foto($n) { $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object System.Drawing.Bitmap $b.Width, $b.Height; [System.Drawing.Graphics]::FromImage($i).CopyFromScreen(0, 0, 0, 0, $i.Size); $i.Save("$pwd\$n.png") }
function Bien($c, $t) { if ($c) { "ok    $t" } else { "FALLO $t"; $script:mal++ } }
function Espera($s, $que) { for ($i = 0; $i -lt $s; $i++) { if (& $que) { return $true }; Start-Sleep 1 }; return $false }
function Dentro($orden, $log) { Invoke-CommandInDesktopPackage -PackageFamilyName $p.PackageFamilyName -AppId App -Command cmd.exe -Args "/c `"`"$($p.InstallLocation)\python\python.exe`" $orden > `"$log`" 2>&1`"" }
$script:mal = 0
$casa = "$env:USERPROFILE\cam-ui"; $videos = [Environment]::GetFolderPath('MyVideos') + '\cam-ui'
$antes = "$env:LOCALAPPDATA\Programs\cam-ui"                                    # donde vive el instalado de la web
Get-Process OneDrive -ErrorAction SilentlyContinue | Stop-Process -Force
python tools\store\pantalla_grande.py; Start-Sleep 3

'== suelto, sin instalar'
$env:CAMUI_DATA = "$pwd\datos"
$d = Start-Process "$pwd\paquete\python\python.exe" -ArgumentList '-X', 'faulthandler', "$pwd\paquete\app\arranca.py" -PassThru -RedirectStandardOutput suelto-out.txt -RedirectStandardError suelto-err.txt
$null = Espera 60 { (Test-Path datos\camui.log) -and ((Get-Content datos\camui.log -Raw -Encoding UTF8) -match 'dispositivos:') }; Start-Sleep 8; Foto 'suelto'
Bien (-not $d.HasExited) "sigue abierto ($($d.ExitCode))"
Get-Content suelto-out.txt, suelto-err.txt | Select-Object -Last 40
if (-not $d.HasExited) { Stop-Process $d -Force }; Get-Process ffmpeg -ErrorAction SilentlyContinue | Stop-Process -Force
Remove-Item Env:CAMUI_DATA

'== instalar'
$id = Get-Content tools\store\identidad.json -Raw -Encoding UTF8 | ConvertFrom-Json
$c = New-SelfSignedCertificate -Type Custom -Subject $id.editor -KeyUsage DigitalSignature -CertStoreLocation Cert:\CurrentUser\My -TextExtension @('2.5.29.37={text}1.3.6.1.5.5.7.3.3', '2.5.29.19={text}')
Export-Certificate -Cert $c -FilePath prueba.cer | Out-Null; Import-Certificate -FilePath prueba.cer -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
Copy-Item cam-ui.msix firmado.msix; & "$env:KIT\signtool.exe" sign /fd SHA256 /sha1 $c.Thumbprint firmado.msix | Select-Object -Last 2
# quien ya lo tenia de la web: sus ajustes de siempre, con la pantalla de este PC en el mosaico
python tools\store\prueba_ajustes.py $antes
$t = Get-Date; Add-AppxPackage firmado.msix; $p = Get-AppxPackage $id.nombre
Bien ($null -ne $p) "instalado en $([int]((Get-Date) - $t).TotalSeconds) s: $($p.PackageFullName)"
if (-not $p) { Get-AppxLastError; exit 1 }

'== abrir'
Start-Process "shell:AppsFolder\$($p.PackageFamilyName)!App"
$log = "$casa\camui.log"
Bien (Espera 90 { (Test-Path $log) -and ((Get-Content $log -Raw -Encoding UTF8) -match 'dispositivos:') }) "registro en $casa"
Start-Sleep 20; Foto 'store-1'
$pr = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like "$($p.InstallLocation)*" }
$pr | ForEach-Object { '  {0,-12} {1}' -f $_.Name, ($_.CommandLine + '').Substring(0, [Math]::Min(150, ($_.CommandLine + '').Length)) }
Bien ($pr | Where-Object Name -eq 'pythonw.exe') 'el programa sigue abierto'
Bien ($pr | Where-Object Name -eq 'ffmpeg.exe') 'el ffmpeg de dentro esta en marcha (vista previa de la pantalla)'
# el paquete va sin Duplicar pantalla del iPhone, aunque los ajustes de la web la trajeran encendida
Bien (-not (Get-Process uxplay -ErrorAction SilentlyContinue)) 'sin Duplicar pantalla: no hay nada suyo en marcha'
$todo = Get-ChildItem $p.InstallLocation -Recurse -File; $suyo = $todo | Where-Object Name -match 'uxplay|gstreamer|airplay|^(lib)?gst'
Bien (($todo.Count -gt 1000) -and -not $suyo) "ni uno de sus archivos entre los $($todo.Count) del paquete $($suyo.Name)"
$dice = $todo | Where-Object { $_.Extension -in '.md', '.txt', '.xml' -and $_.FullName -notlike '*\python\*' } | Where-Object { (Get-Content $_.FullName -Raw -Encoding UTF8) -match 'duplicar\s+pantalla|uxplay|gstreamer' }
Bien (-not $dice) "ni lo mencionan sus textos $($dice.FullName)"
$txt = Get-Content $log -Raw -Encoding UTF8
Bien ($txt -match 'de la tienda') 'sabe que es el de la tienda'
Bien ($txt -match 'ajustes tra') 'trajo los ajustes del instalado de la web'
Bien ((Test-Path "$casa\config.json") -and (Test-Path "$casa\phonecam_ca_key.pem")) 'ajustes y certificados en la carpeta del usuario'
python tools\store\prueba_pagina.py; Bien ($LASTEXITCODE -eq 0) 'la pagina para los moviles responde'

'== grabar (F9) y parar'
$w = New-Object -ComObject WScript.Shell
$null = $w.AppActivate([int](Get-Process pythonw | Where-Object MainWindowTitle | Select-Object -First 1 -ExpandProperty Id)); Start-Sleep 1; [System.Windows.Forms.SendKeys]::SendWait('{F9}'); Start-Sleep 12; Foto 'store-2'
$null = $w.AppActivate([int](Get-Process pythonw | Where-Object MainWindowTitle | Select-Object -First 1 -ExpandProperty Id)); Start-Sleep 1; [System.Windows.Forms.SendKeys]::SendWait('{F9}')
$null = Espera 30 { Get-ChildItem "$videos\*.mp4" -ErrorAction SilentlyContinue }; Start-Sleep 8
$v = Get-ChildItem "$videos\*.mp4" -ErrorAction SilentlyContinue | Select-Object -First 1
Bien ($null -ne $v) "grabacion en $videos"
if ($v) { $r = & "$pwd\paquete\app\bin\ffmpeg.exe" -hide_banner -i $v.FullName -f null - 2>&1 | Out-String; ($r -split "`n" | Select-String 'Duration|Video:|frame=' | Select-Object -Last 4); Bien ($r -match 'Duration: 00:00:(0[6-9]|1\d)') 'se reproduce y dura lo suyo' }

'== arrancar con Windows, desde dentro'
Dentro "`"$pwd\tools\store\prueba_arranque.py`"" "$env:USERPROFILE\arranque.txt"; $null = Espera 40 { (Test-Path "$env:USERPROFILE\arranque.txt") -and ((Get-Content "$env:USERPROFILE\arranque.txt" -Raw) -match 'FIN') }
Get-Content "$env:USERPROFILE\arranque.txt" -Encoding UTF8
Bien ((Get-Content "$env:USERPROFILE\arranque.txt" -Raw) -match 'encender True') 'se puede encender y apagar'
Bien ((Get-Content "$env:USERPROFILE\arranque.txt" -Raw) -match 'del iPhone: False False False') 'Duplicar pantalla: apagada, y la pagina del movil no la menciona'
Bien ((Get-Content "$env:USERPROFILE\arranque.txt" -Raw) -match 'version nueva en la tienda:') 'puede preguntar a la tienda si hay version nueva'

'== cortafuegos'
$fw = Get-NetFirewallApplicationFilter -PolicyStore ActiveStore -ErrorAction SilentlyContinue | Where-Object { $_.Program -like '*cam-ui*' -or $_.Package -like '*cam-ui*' }
$fw | ForEach-Object { $g = $_ | Get-NetFirewallRule; '  {0} {1} {2} {3}' -f $g.Direction, $g.Action, $g.Profile, $_.Program }
Bien ((@($fw).Count -ge 3) -and -not ($fw.Program -match 'uxplay')) "reglas de entrada puestas por el paquete: $(@($fw).Count)"

'== camara virtual: la ha puesto y encendido cam-ui al abrirse'
pip install -q opencv-python-headless pygrabber
Select-String -Path $log -Pattern 'mara virtual' -Encoding UTF8 | Select-Object -First 6 | ForEach-Object { '  ' + $_.Line.Substring(0, [Math]::Min(150, $_.Line.Length)) }
# como administrador (este Windows lo es siempre) y como un programa normal, que es lo que son Zoom o Chrome
python tools\store\prueba_lee_camara.py 2>&1 | ForEach-Object { "$_" }
"como administrador: codigo $LASTEXITCODE"
$py = (Get-Command python).Source
"@echo off`r`ncd /d `"$pwd`"`r`n`"$py`" tools\store\prueba_lee_camara.py camara.png > lee.txt 2>&1`r`necho codigo %errorlevel% >> lee.txt" | Out-File lee.cmd -Encoding ascii
runas /trustlevel:0x20000 "cmd /c `"$pwd\lee.cmd`""
$null = Espera 40 { (Get-Content lee.txt -Raw -ErrorAction SilentlyContinue) -match 'codigo \d' }
Get-Content lee.txt -Encoding UTF8; Bien ((Get-Content lee.txt -Raw) -match 'codigo 0') 'otro programa ve el mosaico del cam-ui del paquete'

'== donde ha escrito'
$priv = "$env:LOCALAPPDATA\Packages\$($p.PackageFamilyName)"
Get-ChildItem $priv -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.FullName -notmatch 'Settings|SystemAppData' } | Select-Object -First 15 | ForEach-Object { '  ' + $_.FullName.Substring($priv.Length) }
Bien (-not (Get-ChildItem $priv -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '\.mp4$|config\.json|camui|phonecam' })) 'nada suyo en la copia privada de AppData'
Get-ChildItem $casa | ForEach-Object { '  ' + $_.Name }
Select-String -Path $log -Pattern 'ERROR|EXCEPCION|Traceback|Permission|denegado|WARNING' -Encoding UTF8 | Select-Object -Last 25 | ForEach-Object { '  ' + $_.Line }
Bien (-not ((Get-Content $log -Raw -Encoding UTF8) -match 'EXCEPCION|Traceback')) 'sin errores en el registro'
Copy-Item $log "$pwd\camui-tienda.txt"

'== cerrar y reabrir'
Get-Process pythonw, ffmpeg -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 3
Start-Process "shell:AppsFolder\$($p.PackageFamilyName)!App"; Start-Sleep 20; Foto 'store-3'
Bien (Get-Process pythonw -ErrorAction SilentlyContinue) 'se vuelve a abrir'
Get-Process pythonw, ffmpeg -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 3

'== fotos para la ficha'
$e = Start-Process python -ArgumentList '-u', 'tools\store\escenas.py', "$casa\config.json", '300' -PassThru -WindowStyle Hidden -RedirectStandardOutput escenas.txt
$null = Espera 90 { (Get-Content escenas.txt -ErrorAction SilentlyContinue) -match 'listas' }
Get-Process | Where-Object { $_.MainWindowTitle -and $_.ProcessName -notmatch 'explorer' } | ForEach-Object { $null = $w.AppActivate($_.Id); Start-Sleep -Milliseconds 300; [System.Windows.Forms.SendKeys]::SendWait('% n') }
Start-Process "shell:AppsFolder\$($p.PackageFamilyName)!App"; Start-Sleep 30
function Ventana { [int](Get-Process pythonw | Where-Object MainWindowTitle | Select-Object -First 1 -ExpandProperty Id) }
Add-Type -Namespace Raton -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y); [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, System.UIntPtr e);'
$null = $w.AppActivate((Ventana)); Start-Sleep 1; [System.Windows.Forms.SendKeys]::SendWait('% '); Start-Sleep 1; [System.Windows.Forms.SendKeys]::SendWait('x'); Start-Sleep 8; Foto 'ficha-1'
[System.Windows.Forms.SendKeys]::SendWait('{F9}'); Start-Sleep 12; Foto 'ficha-2'; [System.Windows.Forms.SendKeys]::SendWait('{F9}'); Start-Sleep 8
# el menu Camaras > Anadir, desplegado (no es para la ficha: para ver que opciones hay)
$null = [Raton.U]::SetCursorPos(126, 34); [Raton.U]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); [Raton.U]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep 2
[System.Windows.Forms.SendKeys]::SendWait('{DOWN}'); Start-Sleep 1; [System.Windows.Forms.SendKeys]::SendWait('{RIGHT}'); Start-Sleep 2; Foto 'menu'
1..3 | ForEach-Object { [System.Windows.Forms.SendKeys]::SendWait('{ESC}'); Start-Sleep -Milliseconds 400 }
# el boton Sincronizar, arriba a la derecha
$null = [Raton.U]::SetCursorPos(1755, 78); [Raton.U]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); [Raton.U]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep 5; Foto 'ficha-3'
python -c "from PIL import Image; [Image.open(f).crop((0, 0, 1920, 1032)).save(f) for f in ('ficha-1.png', 'ficha-2.png', 'ficha-3.png')]"
Get-Process pythonw, ffmpeg -ErrorAction SilentlyContinue | Stop-Process -Force; Stop-Process $e -Force -ErrorAction SilentlyContinue; Start-Sleep 3
Copy-Item $log "$pwd\camui-ficha.txt"

'== desinstalar'
Remove-AppxPackage $p.PackageFullName
python -c "from pygrabber.dshow_graph import FilterGraph as G; n = G().get_input_devices(); print('  camaras, recien desinstalado:', n); g = G()
try: g.add_video_input_device(n.index('cam-ui'))
except Exception as e: print('  abrirla:', type(e).__name__)
n = G().get_input_devices(); print('  despues:', n); raise SystemExit(len(n))"; Bien ($LASTEXITCODE -eq 0) 'la camara virtual se quita sola al desinstalar'
Bien ((Test-Path "$casa\config.json") -and (Get-ChildItem "$videos\*.mp4" -ErrorAction SilentlyContinue) -and -not (Get-AppxPackage $id.nombre)) 'al desinstalar, los ajustes y las grabaciones se quedan'
"fallos: $script:mal"; if ($script:mal) { exit 1 }
exit 0
