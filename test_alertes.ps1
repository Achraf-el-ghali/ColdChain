# Test de la chaine du froid : envoie le tableau du professeur (5, 10, 4, 9 °C)
# puis une excursion de 5 mesures a 11 °C (escalade op1 -> op2 -> op3) et un retour a 5 °C.
# Avant de lancer : demarrer le serveur  .\.venv\Scripts\python.exe manage.py runserver 0.0.0.0:8000
# Lancer : & C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -ExecutionPolicy Bypass -File .\test_alertes.ps1
# Plage normale par defaut : 2 <= T <= 8 (modifiable dans /admin -> Configuration).
# Equivalent sans PowerShell : python manage.py simuler_capteur --scenario prof

param([string]$url = "http://127.0.0.1:8000/api/post")

$tests = @(
    @{ temp = 5.0;  attendu = "incident 0, compteur 0" },
    @{ temp = 10.0; attendu = "incident 1, compteur 1 -> op1 prevenu" },
    @{ temp = 4.0;  attendu = "incident 0, compteur 0 -> retour a la normale" },
    @{ temp = 9.0;  attendu = "incident 1, compteur 1 -> op1 prevenu" },
    @{ temp = 11.0; attendu = "compteur 2" },
    @{ temp = 11.0; attendu = "compteur 3 -> op2 prevenu (severe)" },
    @{ temp = 11.0; attendu = "compteur 4" },
    @{ temp = 11.0; attendu = "compteur 5 -> op3 prevenu (critique)" },
    @{ temp = 5.0;  attendu = "retour a la normale : fin de l'incident" }
)

Write-Host "Temp.     | incident compteur op1 op2 op3 | attendu"
foreach ($t in $tests) {
    $json = @{ temp = $t.temp; hum = 50.0 } | ConvertTo-Json -Compress
    try {
        $r = Invoke-RestMethod -Uri $url -Method Post -Body $json -ContentType "application/json"
        $ligne = "{0,5} °C  |    {1}        {2}      {3}   {4}   {5}  | {6}" -f $t.temp, [int]$r.incident, $r.compteur, [int]$r.op1, [int]$r.op2, [int]$r.op3, $t.attendu
        $couleur = if ($r.incident) { "Red" } else { "Green" }
        Write-Host $ligne -ForegroundColor $couleur
    }
    catch {
        $code = $_.Exception.Response.StatusCode.value__
        if (-not $code) { $code = "aucune reponse (serveur arrete ?)" }
        Write-Host ("{0} °C -> ECHEC, code HTTP : {1}" -f $t.temp, $code) -ForegroundColor Red
    }
    Start-Sleep -Seconds 1
}

Write-Host ""
Write-Host "Voir le tableau de bord (http://127.0.0.1:8000/), le journal (/journal/) et les alertes Telegram / Gmail."
