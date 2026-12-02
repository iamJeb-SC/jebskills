# Shows one Windows toast. notify_finished.py launches this detached, as
# powershell -NoProfile -File "<this file>" -Title "..." -Message "...", when a /work run
# reaches done. A local script needs nothing from the execution policy beyond the
# CurrentUser RemoteSigned already set, and it exits quietly on any failure because
# nothing is reading its output.

param(
    [string]$Title = "/work",
    [string]$Message = ""
)

try {
    $null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
    $null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]

    $xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
    $lines = $xml.GetElementsByTagName("text")
    $null = $lines.Item(0).AppendChild($xml.CreateTextNode($Title))
    $null = $lines.Item(1).AppendChild($xml.CreateTextNode($Message))
    $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)

    # The AppUserModelID Windows PowerShell registers for itself, so the toast needs no
    # shortcut or app registration of its own.
    $appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
}
catch {
    exit 0
}
exit 0
