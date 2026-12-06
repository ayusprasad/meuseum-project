param([string]$OutputDir = (Join-Path $env:TEMP 'museum-voice-fixtures'))
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$questions = @(
'What materials were used?',
'When was this artwork made?',
'Where was this artifact made?',
'Who made this painting?',
'What is the size of this artwork?',
'What does the museum record say about this work?',
'Describe the figure in the painting.',
'What is the history of this object?',
'What does the sculpture represent?',
'Tell me about the artist.',
'How was this object created?',
'Which culture does this artifact come from?',
'What does the museum say about this portrait?',
'What materials and techniques were used?',
'What is the accession number of this object?'
)
$rows=@();$i=0
foreach($question in $questions){
 $i++;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer
 $voice=if($i % 2){'Microsoft David Desktop'}else{'Microsoft Zira Desktop'}
 $s.SelectVoice($voice);$path=Join-Path $OutputDir ('question-{0:D2}.wav' -f $i)
 $s.SetOutputToWaveFile($path);$s.Speak($question);$s.SetOutputToNull();$s.Dispose()
 $rows+=@{id=$i;question=$question;voice=$voice;filename=([IO.Path]::GetFileName($path))}
}
$india=New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $india.SelectVoice('Microsoft Ravi')
    $india.SetOutputToWaveFile((Join-Path $OutputDir 'india-voice.wav'))
    $india.Speak('What materials were used?')
    $india.SetOutputToNull()
    Write-Output 'Created an additional English India fixture.'
} catch { Write-Output 'English India voice unavailable; skipped the extra fixture.' }
finally { $india.Dispose() }
$rows | ConvertTo-Json -Depth 3 | Set-Content -Encoding utf8 (Join-Path $OutputDir 'manifest.json')
Write-Output "Created $($rows.Count) synthetic WAV fixtures in $OutputDir."
