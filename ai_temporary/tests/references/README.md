# 基準曲

`basic/` の曲を書き出した音が `basic.wav` と 16 ビットの値で ±1 以内かを、自動試験で比べる。8 種類の音源、和音と単音、ドラム、音程と音量の変化、テンポの変更、ループを含む。

合成やミックスを意図して変えた場合は、次のコマンドで更新し、理由を表に書く。

```powershell
.\rmm.bat render ai_temporary\tests\references\basic\basic.rmm.json --output ai_temporary\tests\references\basic.wav --rate 22050 --force
```

| 日付 | エンジンの版 | 理由 |
| --- | --- | --- |
| 2026-12-17 | 0.3.0 | 初回の作成 |
