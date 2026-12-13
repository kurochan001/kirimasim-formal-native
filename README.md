# kirimasim-formal-native

C++23 と kirimasim と同じ固定版の slang を使った、単一クロック・1ビット制御回路の有界モデル検査器です。型が確定した AST から各サンプルの遷移と検査条件を構成し、Z3 で順に判定します。検証用の初期実装です。

## はじめての方へ

- [フォーマル検証入門](docs/getting-started.ja.md)では、1ビットの回路を使って、反転するはずの出力が変わらない反例を読み解きます。ビルド前でも表を追って学べます。
- [用語集](docs/glossary.ja.md)では、SVA の記号、BMC、Z3 の応答、`report.json` の項目を調べられます。
- [よくある質問（FAQ）](docs/faq.ja.md)では、検査の深さの決め方、カバーが未達のときの切り分け、終了値とエラーへの対処を説明します。

## 開発計画

- [開発計画](docs/development-plan.ja.md)に、今後の段階、完了条件、先に決めることをまとめています。
- [2026年12月13日のレビューの記録](docs/notes/review-2026-12-13.ja.md)に、確認した環境、見つけた問題、まだ確認していないことがあります。

## ビルド

Linux、CMake 3.28 以上、C++23 対応コンパイラー、Ninja、Python 3.10 以上、Git を使います。検証した環境は GCC 14.2、CMake 3.31.10、Python 3.12 です。下記の方法を一つ選んでください。

### 既存の kirimasim のビルドを使用

手元で検証した経路です。kirimasim の KBUILD は、下記の構成で生成した固定版のビルドディレクトリに置き換えてください。Z3 はここでは wheel の C++ ヘッダーと共有ライブラリを使用します。

~~~bash
export KBUILD="$(cd ../kirimasim/build && pwd)"
python3 -m venv .venv
.venv/bin/python -m pip install z3-solver==5.3.3.0
export Z3_ROOT="$(.venv/bin/python -c 'import pathlib,z3; print(pathlib.Path(z3.__file__).parent)')"
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DKIRIMASIM_BUILD="$KBUILD" -DZ3_ROOT="$Z3_ROOT"
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
~~~

利用する kirimasim は [2772e55f](https://github.com/kurochan001/kirimasim/tree/2772e55f59805d366c3e7621301860683f3605ea) です。Linux の単一構成 Ninja、静的 slang、スレッド有効、SLANG_USE_MIMALLOC=OFF、同一の C++ ABI が前提です。kirimasim 側は KIRIMASIM_WITH_Z3=OFF、KIRIMASIM_WITH_DPI=OFF でも動作します。

### 独立ビルド

次の設定ではソースを固定コミットから取得します。初回はネットワークと長いビルド時間が必要です。Z3_USE_LIB_GMP=OFF を指定します。既存のビルドを流用する手順とディレクトリを分けます。

~~~bash
cmake -S . -B build-standalone -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build-standalone --target kirimasim-formal-native -j2
ctest --test-dir build-standalone --output-on-failure
~~~

## 実行方法

~~~bash
build/kirimasim-formal-native toggle 5 examples/toggle.sv out-toggle
cat out-toggle/report.json
~~~

引数は順にトップ名、サンプル数（2〜256）、自己完結した SV ファイル、新規出力先です。出力先の上書きは拒否します。結果形式は kirimasim-formal/1 です。上の例では初期値は自由で、時点0から4まで観測します。

| 終了値 | 意味 |
|---|---|
| 0 | 全対象が BOUNDED_SAFE または COVERED。指定深さ内での判定です |
| 1 | FAILED。反例の入力とレジスタを trace に保存します |
| 2 | INCONSISTENT、入力不正、対応範囲外、対象0件。入力エラーではレポートも出力先も作成しません |
| 3 | 実行エラー |
| 4 | INCONCLUSIVE。範囲内の未到達、ソルバーの未決着など |

## 対応範囲

- トップは1個、ANSI ポート、タイミング制御は posedge clk、データは1ビットの入力とレジスタです。logic も2値として探索します。未初期化の状態は0と1の両方を許可します。1ビット定数による宣言初期値に対応します。
- always_ff と always、if/else、順次ブロック、ノンブロッキング代入を扱います。同一プロセス内の競合は最後の有効な代入を優先し、右辺は更新前の状態を参照します。複数ドライバーは拒否します。
- 名前付きの並行 assert、assume、cover を扱います。同じ時点の含意を assert と assume に、次周期含意を assert に使えます。$past(x) は次周期含意の後件に限定します。カバーは単純な式を使います。
- 各時点で仮定を先に確認します。経路が途中で消失した場合は first_illegal と、それより前に見つかった反例を保持します。最後の時点で始まった未完了の次周期含意は次の深さで検査してください。
- 階層、パッケージや $unit の信号の参照、配列、多ビット演算、明示 X/Z、非同期リセット、複数クロック、disable iff（default disable iff を含む）、連続代入、一般の SVA、非有界証明は初期版の対象外です。重要な入力の組合せは明示的な cover で検査します。空虚性全般の自動検査は未実装です。
- Z3 の1問あたりの制限は3秒です。プロセス全体の予算は呼び出し側で管理します。入力は信頼できるローカルファイルに限ります。

## 依存と許諾

新規コードは [Apache-2.0 WITH LLVM-exception](LICENSE) です。slang は [1340a98f・MIT](https://github.com/kurochan001/slang/blob/1340a98f4ff8bf99fbde96724772d7c2caace103/LICENSE)、Z3 は [430d19e6・MIT](https://github.com/Z3Prover/z3/blob/430d19e697e2ec9bad79ff210d41b4a7a5fcfa3e/LICENSE.txt) を基準にします。第三者の実行物は同梱していません。再配布前にビルドに含める推移的依存と表示条件を確認してください。
