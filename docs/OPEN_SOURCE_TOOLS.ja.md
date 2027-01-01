# kirimasim-formal-native が認めているオープンソースツールと用途

[English](OPEN_SOURCE_TOOLS.md) · [README](../README.ja.md) · [AI 開発方針](../AI_POLICY.ja.md)

判定ごとに手法、仮定、深さを記録します。有界探索で反例が見つからなかった場合と帰納法で証明が成立した場合を区別します。

表では最低要件（≥）、固定版、動作確認例を区別します。ツールは記載した用途に限って使います。

| ツール | 認められている用途 | 利用条件と制限 | 根拠 |
| --- | --- | --- | --- |
| slang | 入力設計をエラボレートし、言語機能の対応範囲を確認します。 | 固定した版を使い、未対応の構文とプロパティ違反を区別します。 | [CMakeLists.txt](../CMakeLists.txt) · [README](../README.ja.md) |
| Z3 | 選んだ検査手法の制約を解きます。 | ソルバーの版、制限、応答を記録します。unknown の場合は未決着とします。 | [リファレンス](reference.ja.md) · [CMakeLists.txt](../CMakeLists.txt) |
| kirimasim-formal-tests、kirimasim | 共通回帰を実行し、反例を再生します。 | 独立に求めた期待値と照合し、元のトレースを残します。 | [README](../README.ja.md) |
| CMake ≥ 3.28、Ninja、GCC / Clang、CTest、Python ≥ 3.12 | ネイティブ検査器をビルドし、テストします。 | C++23 対応のコンパイラを使います。CI のコンパイラの版は動作確認例です。 | [README](../README.ja.md) · [native.yml](../.github/workflows/native.yml) |

## 一覧にない用途とソースコードの扱い

一覧にないツールや用途は、名前、版、目的、根拠にしたい情報を添えて事前に[保守者に確認](https://github.com/kurochan001/kirimasim-formal-native/issues/new/choose)してください。CI で使用した実績だけで、出力を期待値の根拠にはできません。

ツールの実行許可はソースの閲覧や移植の許可を含みません。実装担当には GPL・LGPL のソースを渡しません。[商用 EDA ツールの制限と承認手順](../AI_POLICY.ja.md)に従ってください。
