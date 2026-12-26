# 09 実行環境

動作環境、ライブラリ、構成、導入と起動の方法は確定（R06、R07、D10）。決定の理由は [仕様決定項目](03-Decisions.md) に示す。RetroSoundMaster の実行環境とできるだけ揃える。

## 動作環境

| 項目 | 内容 |
| --- | --- |
| OS | Windows 11 を正式対応とする。他の OS は、特定の OS に依存する処理を避けて作り、動作確認は初版の後に行う |
| Python | 3.12 以上。PATH に登録されていること。3.15.3 で動作を確認した |
| 配布の形 | ソースコードとバッチファイル。単体の exe は作らない |

## ライブラリ

版は RetroSoundMaster で確認済みのものに揃える。

| ライブラリ | 用途 | 導入 | 版 | ライセンス |
| --- | --- | --- | --- | --- |
| `retro_synth` | 音色の検証と合成 | 必須。リポジトリに同梱 | 0.3.0 | 自作 |
| NumPy | 合成、ミックス、分析 | 必須 | 2.5.5 | BSD ほか |
| PySide6-Essentials | GUI | 必須 | 6.12.1 | LGPL v3 など |
| sounddevice | 試聴 | 必須 | 0.5.6 | MIT |
| soundfile | Ogg Vorbis の書き出しと照合 | 任意 | 0.14.0 | BSD。内部の libsndfile は LGPL v2.1 |
| pytest、mido | 試験 | 開発用 | 9.2.0、1.3.3 | MIT |

- WAV と MIDI の読み書き、Ogg のループ情報の書き込みには外部ライブラリを使わない。MIDI は試験で mido でも読み込み、自前の書き出しと読み戻しが同じ誤りをしていないか確かめる。
- 版は間接的に導入されるものも含めて固定し、必須は `requirements.txt`、任意は `requirements-ogg.txt`、開発用は `ai_temporary/requirements-dev.txt` に書く。
- コマンドは PySide6 と sounddevice を読み込まない。必要なのは `rmm gui` と `rmm-gui.bat` に限る。soundfile は Ogg を扱うときだけ読み込む。
- 長い音を soundfile に一度に渡すと異常終了するため、4,096 標本ずつに分けて渡す。
- Ogg の品質は、soundfile の `compression_level` に「1 − 品質 ÷ 10」を渡して指定する。

### 利用できない場合

| 状況 | 動作 |
| --- | --- |
| soundfile がない | Ogg の書き出しだけを `library_missing` とし、導入コマンドを示す。GUI では Ogg を選べない状態にして、同じコマンドを表示する。WAV と MIDI は使える |
| soundfile を読み込めない、Vorbis に対応していない | `library_broken` とし、再導入のコマンドを示す |
| 再生機器または sounddevice を使えない | GUI に理由を示す。編集、分析、すべての書き出しは使える |

導入コマンドは、ツールを動かしている Python のパスを使い、PowerShell に貼り付けて実行できる形で示す。書き出しの最中に自動で導入することはない。

## 合成エンジンの同梱

- RetroSoundMaster の `packages/retro_synth` から作った wheel を `vendor/` に置く。ソースコードはコピーしない。
- `vendor/README.md` に版、元のコミット、更新の手順を、`vendor/SHA256SUMS` にハッシュを記録する。`setup.bat` は導入前にハッシュを照合し、違う場合は中止する。
- エンジンと音色の JSON Schema は同じ wheel に入っているため、両方の版が常に揃う。
- 更新するときは、RetroSoundMaster 側で版を上げてから wheel を作り、差し替える。同じ版のまま内容を変えない。基準音との比較で音の変化を確かめ、記録してから採用する。
- エンジンの修正は RetroSoundMaster 側で行い、本リポジトリでは変更しない。

## フォルダ構成

```text
RetroMusicMaster/
	documents/
	Manual/			利用者向けのマニュアル（HTML）
	ReleaseNote/	更新履歴（HTML）
	Samples/		見本の曲と試聴用の Ogg。ツールは実行時に参照しない
	preset_tones/	登録して使う音色と索引
	preset_patterns/	定番パターンのデータ。音源ごとに分ける
	Output/			保存先の指定なしで AI が作った曲と音声。必要なときに作り、Git に含めない
	.claude/		Claude Code の設定。応答の終了時に、画面の操作を戻す
	.codex/			Codex の設定。同上
	.rmm/			AI の作業状態と、フックの記録。自動で作り、Git に含めない
	ai_temporary/	開発用。消してもツールの動作に影響しない。次の 3 つだけを Git に含める
		tests/		自動試験と基準音
		tools/		ループの継ぎ目を確かめるページの作成
		requirements-dev.txt	開発用ライブラリの一覧
	retro_music_master/
		song/		曲の読み込み、検証、編集、保存
		synthesis/	音符の合成、再利用、ミックス、分析
		output/		MIDI、WAV、Ogg の書き出し
		cli/		コマンド
		gui/		画面、編集、試聴
	tools/			導入の処理（setup.bat から呼び出す）と、画面の操作を戻す処理（AI のフックから呼び出す）
	vendor/
	README.md		利用者向けの説明書
	SoftwareInfo.json	名称、版、制作者、ライセンスなどの情報
	LICENSE.txt、LICENSE.ja.txt	ツールのライセンス（MIT）。英語の原文と日本語の参考訳
	setup.bat、rmm.bat、rmm-gui.bat
```

`Output/` の使い方は [開発方針](../AGENTS.md#曲と出力ファイルの保存先) に示す。

`.claude/settings.json` と `.codex/hooks.json` のフックは、このリポジトリを開いた Claude Code と Codex だけで働く。

依存の向きは、`cli` と `gui` から `output`、`synthesis`、`song` への一方向とする。`song`、`synthesis`、`output` は、画面と再生機器を扱わない。

## 導入と起動

| ファイル | 役割 |
| --- | --- |
| `setup.bat` | ツールのフォルダ内に専用の Python 環境（`.venv`）を作り、ライブラリを導入する。`--dev` で開発用も導入する |
| `rmm.bat` | コマンドを実行し、終了コードをそのまま返す |
| `rmm-gui.bat` | GUI を起動する。曲 JSON をドラッグして開くこともできる |

- `setup.bat` は、PATH に 3.12 以上の Python がない場合、警告と必要な版を示して終了する。Python 自体は導入しない。
- Python は PATH から探し、場所をバッチファイルに書かない。複数ある場合は、PATH で最初に見つかったものを使う。`setup.bat` は、PATH 上の場所と実際に使う Python の版を、絶対パスで表示する。
- PATH に Python がない場合は警告する。専用の環境が使えれば、`rmm.bat` と `rmm-gui.bat` は警告だけで動作を続ける。`rmm.bat` の警告と案内は標準エラー出力に書き、標準出力の JSON には混ぜない。
- 専用の環境は、作成に使った Python の場所を内部に記録する。その Python の削除などで動かなくなった場合は、PATH の Python の場所を示し、`setup.bat` の再実行を案内する。終了コードは 4 とする。
- `setup.bat` は、専用の環境が動かない場合と、PATH の Python と版（3.15 など）が違う場合に、環境を作り直す。
- 必須ライブラリの導入に失敗した場合はエラーで終了する。soundfile だけの失敗は警告とし、残りの準備を完了する。
- `setup.bat` は繰り返し実行でき、足りないライブラリと版の違いだけを直す。RetroSoundMaster の環境とは共有しない。
- `rmm.bat` と `rmm-gui.bat` は、専用の環境がない場合、`setup.bat` の実行を案内して終了する。`rmm.bat` はこの場合も結果を JSON で返し、終了コードは 4 とする。
- バッチファイルは自身の場所を基準にツールを探す。どのフォルダから実行しても動き、日本語や空白を含むパスに対応する。相対パスの引数は、実行したフォルダを基準とする。
- PATH は自動で変更しない。
- バッチファイルの改行は CRLF、その他の文書とコードは LF とし、`.gitattributes` で固定する。

他の OS 向けのシェルスクリプトは、指示があるまで作成しない。

## 利用者ごとの設定

GUI の窓の大きさ、前回の書き出し設定、試聴の設定、最近使った曲、未保存の編集内容の控えは、ツールのフォルダ直下の `.system/` に保存する。以前の保存先（Windows では `%LOCALAPPDATA%\RetroMusicMaster`）に残っていれば、起動したときに移す。保存の競合を防ぐロックも `.system/locks/` に置き、使い終えたら消す。曲 JSON には含めない。設定が壊れている場合は初期値で起動し、知らせる。コマンドはこの設定を使わない。

## マニュアルとリリースノート

どちらも HTML とし、通信なしでブラウザから直接開けるようにする。

- **マニュアル（`Manual/`）:** GUI の操作方法、AI が作成して人間が手直しするという基本の使い方、AI が使うコマンド、サンプルの試聴を載せる。試聴は `Samples/{曲名}/output/{曲名}.ogg` を再生し、ファイルへのリンクも付ける。サンプル「crisis_01」は PCM 6 トラックで構成し、曲頭から60秒でループする。
- **リリースノート（`ReleaseNote/index.html`）:** 1 つのファイルに、これまでの更新履歴を新しい順に載せる。版の見出し（`Version X.Y.Z`）の下に、日付（`yyyy/mm/dd`）と更新内容を並べる。時刻は書かず、同じ日付は 1 つにまとめる。
- 版を上げるのは、利用者の指示があったときだけとする。指示がなければ、更新履歴は最も新しい版の下に加える。
- 更新のたびに行うことは [開発方針](../AGENTS.md#更新のたびに行うこと) に示す。

## ライセンスの注意点

外部ライブラリは利用者の環境で導入し、ツールには同梱しない。exe での配布や、ツールの公開・販売を行う場合は、ライセンス文の添付や LGPL の条件を改めて確認する。ツール自体は MIT ライセンスとし、直下に英語の原文（`LICENSE.txt`）と日本語の参考訳（`LICENSE.ja.txt`）を置く。効力を持つのは英語の原文とする。著作権者は DS-Works とする。
