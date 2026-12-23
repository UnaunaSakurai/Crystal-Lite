# Crystal Lite 0.15.0　Windows 11 x64

## できること

既存のcifファイルの編集やスーパーセルの構築、MACE-MP-0を用いた構造最適化、分子動力学シミュレーションおよび原子の軌跡を表示することができます。
新しい結晶構造の作成や粉末XRDピークの生成にも対応しています。

## 利用方法

1. Windows 実行用 ZIP をすべて展開します。
2. `bin/crystal-lite.exe` を起動し、「ファイル → 開く」で CIF を選びます。OpenGL 3.3 以上に対応するドライバーが必要です。
3. 構造表示、編集、粉末 XRD、保存済み軌跡の再生には Python は不要です。モデル試算、最適化、MD を初めて使うときはアプリを閉じて `Setup-CrystalLite.cmd` を実行します。詳細は [計算環境の準備](Setup-Windows.md) を参照してください。

## 使用ライブラリ

Crystal Lite is based in part on the work of the Qwt project (https://qwt.sourceforge.io/).
This software utilizes MACE-MP-0 for interatomic potential calculations. If you use this tool in your research, please also cite the original MACE-MP-0 paper:

- Batatia, I., et al. *"A foundation model for atomistic materials chemistry."* arXiv:2401.00096 (2024).

同梱ライブラリのライセンス・権利通知は `share/doc/crystal-lite/` を参照してください。
