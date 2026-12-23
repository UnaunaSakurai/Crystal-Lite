# Crystal Lite 計算環境の自動セットアップ（Windows 11 x64）

結晶の表示・編集や粉末 XRD には Python は不要です。モデル試算、構造最適化、MD を行う端末で、利用する Windows ユーザーごとに一度実行します。管理者権限や PowerShell の実行ポリシー変更は不要です。

## 使い方

1. 信頼できる配布 ZIP をすべて展開します。
2. 下の配置を確認し、Setup-CrystalLite.cmd をダブルクリックします。新規作成時はインターネット接続と数 GB の空き容量を用意してください。Python、ライブラリ、モデルの取得と試算には時間がかかります。
3. `Setup complete. Restart Crystal Lite.` が出たら、キーを押して閉じます。bin 内の crystal-lite.exe を起動し、CIF を開いて「計算」→「詳細」で Python のパスを確認し、「環境診断」を実行します。

```text
crystal-lite-...-win64\
  Setup-CrystalLite.cmd
  Setup-Windows.md
  setup\prepare.py
  bin\crystal-lite.exe
  bin\worker\mace_worker.py
  bin\worker\requirements.txt
  bin\worker\windows-cpu.txt
  …その他の DLL、ファイル
```

起動用ファイルと setup フォルダーの両方を bin の中に置いても動作します。ZIP の中から直接実行しないでください。

## 既存 Python がある場合

- LITE_MACE_PYTHON、アプリの保存済み設定、%USERPROFILE%\crystal-mace\Scripts\python.exe、アクティブな仮想環境、専用 Python、Python 登録情報、標準のインストール先、Anaconda・Miniconda、py ランチャー、PATH などを調べます。Store の起動用エイリアスは除外します。
- 既存の重みがある環境は、アプリと同じワーカーで依存バージョンと重みの SHA-256 を照合します。Si_2 の CPU 試算に成功すると `Reused:` を表示します。この場合、再インストールやモデルのダウンロードはありません。
- 既存環境のパッケージには変更を加えません。ライブラリが不足している場合や版が合わない場合は、利用できる CPython 3.12 x64 を基にユーザー専用の仮想環境を別に作成します。既存の仮想環境を基にした場合、その基となる Python 本体は引き続き必要です。
- 別の場所にある信頼済み Python を優先する場合、展開先で PowerShell から次のように指定できます。この指定は当該シェル限りです。

```powershell
$env:LITE_MACE_PYTHON = 'D:\my venv\Scripts\python.exe'
.\Setup-CrystalLite.cmd --no-pause
$LASTEXITCODE
```

## 新規作成と設定先

- CPython 3.12 x64 が見つからない場合は、GitHub の Astral python-build-standalone 3.12.13（20260728）を取得し、SHA-256 が一致した場合だけ展開します。Windows の curl.exe と tar.exe を使用します。システムの PATH や既定 Python は変更しません。
- 専用の保存先は %LOCALAPPDATA%\CrystalLite\MACE です。env- で始まるフォルダーに仮想環境を作成し、CPU 版 PyTorch 2.5.1 を download.pytorch.org から、残りを PyPI からインストールします。worker の指定版と pip check を確認します。新規構築では CUDA 環境を作成しません。配布 ZIP の bin に含まれる MSVC ランタイム DLL は新しい仮想環境の Library\bin にコピーし、PyTorch が参照できるようにします。
- MACE-MP-0a medium は検証済みの既存ファイルをコピーするか、GitHub の ACEsuit/mace-mp から取得し、SHA-256 を照合します。ZIP に重みは含みません。各配布元のライセンス条件を確認してご利用ください。
- 試算に成功したときだけ、現在のユーザーのアプリ設定 HKCU\Software\CrystalLite\CrystalLite\mace の値 python を更新します。同じ設定を使う別バージョンにも反映されます。変更したい場合は「計算」→「詳細」で選び直せます。通常の計算時にセットアップや通信は行いません。

## 失敗した場合

`Setup failed` の直前のメッセージを確認してください。配置間違い、空き容量、ネットワークや組織のアクセス制限を確認して再実行します。SHA-256 不一致なら取得元と通信環境を確認してください。試算に失敗した新規仮想環境は削除し、既存のアプリ設定を保持します。終了コードは成功が 0、失敗が 0 以外です。

企業端末の制限で実行できない場合は管理者に確認してください。
