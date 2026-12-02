# ssh-terminales.ps1
# Abre 4 pesta¤as en una misma ventana de Windows Terminal desde Windows nativo.

$Hosts = @(
    @{ Title = "g2-es-node-1";       Target = "g2@192.168.136.232" }
    @{ Title = "g2-es-node-2";       Target = "g2@192.168.136.254" }
    @{ Title = "g2-es-node-3";       Target = "g2@192.168.136.247" }
    @{ Title = "g2-logstash-kibana"; Target = "g2@192.168.136.213" }
)

foreach ($h in $Hosts) {
    wt.exe --window 0 new-tab --title "$($h.Title)" ssh $h.Target
    Start-Sleep -Milliseconds 500
}

