# kirimasim-formal-native 開発引き継ぎ

[English](HANDOFF.md) · [README](README.ja.md) · [開発計画](docs/development-plan.ja.md)

2026年12月13日。実装の基準は `f65afec`、共通仕様は [0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md) です。

**現在地**　単一クロック・1ビット制御回路の有界モデル検査（BMC）が動きます。kirimasim と同じ C++ 版 slang で設計を展開し、Z3 に独立した検査式を渡します。次の P2 では、まず幅2のカウンターを使ってビットベクターの演算と反例の読み戻しを実装する案です。

**次の作業**　[開発計画](docs/development-plan.ja.md) の順に進めます。P1.1（入力検査の穴ふさぎ）は [PR #1](https://github.com/kurochan001/kirimasim-formal-native/pull/1) で終わりました。次は P1.2（CI とビルドの検査）、P1.3（時間予算と未達理由の報告）、P4a（1 ビット範囲の帰納的検査）で、後ろの 2 つは kirimasim-unr の要求 N1 と N2 に当たります。多ビット化（P2）の節目と合格条件は計画の第 4 節にまとめ直しました。下の「P2 の推奨順序と合格条件」はその元になった案です。根拠は [2026年12月13日のレビューの記録](docs/notes/review-2026-12-13.ja.md) にあります。

**2026年12月14日のハンドオフ**　シリーズ全体の調査からこのリポジトリに残った作業を、[2026年12月14日のノート](docs/notes/claude-code-handoff-2026-12-14.ja.md)にまとめました。多ビット対応の準備の間も計画の順序を保つことと、共通仕様 0.3 の提案を読むことです。コミットの trailer は `Assisted-by: <ツール>:<モデル>` で、`Co-Authored-By` は付けません。同じ日に保守者が、シリーズのすべてのリポジトリでそろえると決めました。

## 変更前に再現すること

[README](README.ja.md) の既存ビルド利用手順を確認します。Linux での確認構成は C++23、GCC 14.2、CMake 3.31、Ninja、Python 3.12、slang `1340a98f`、Z3 5.3.3 です。`KBUILD` に kirimasim のビルドディレクトリ、`Z3_ROOT` に C++ ヘッダーとライブラリのあるディレクトリを設定し、ここから実行します。

```bash
set -eu
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DKIRIMASIM_BUILD="$KBUILD" -DZ3_ROOT="$Z3_ROOT"
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
tmp=$(mktemp -d build/handoff.XXXXXX)
build/kirimasim-formal-native toggle 5 examples/toggle.sv "$tmp/run"
cat "$tmp/run/report.json"
```

CTest は2つです。`native-smoke` は当初の23項目に、止めるべき入力7項目、定数で偽の式4項目、未対応の入力23項目を加えた57項目を確認します。`native-random-diff` は乱数で作った300設計の判定と反例を、仕様から書いた全列挙と比べます。例題は `BOUNDED_SAFE`、`cp_high` は初期状態が任意なので時点0で到達できます。依存の取得元や ABI を変更するときは別のビルドディレクトリを使います。macOS（arm64、Apple clang 21）でも、slang を固定コミットから取得し Z3 に wheel を使う `build-macos` 構成で、ビルド、CTest、共通テストの42実行を確認済みです。手順は README にあり、共通テストでは `NATIVE` にこの実行ファイルを指定します。独立構成は CMake の設定まで確認済みで、Z3 を含む全依存の再ビルドは未確認です。

## 実装の読み順

[メインの実装](src/main.cpp) は以下の順で追えます。依存とビルド条件は [CMakeLists.txt](CMakeLists.txt)、反例と拒否条件の実例は [tests/smoke.py](tests/smoke.py) にあります。処理の流れと関数の対応は [README の図](README.ja.md#仕組み)にあります。

| 入口 | 守るべき性質 |
|---|---|
| `main` → `Model::read` | slang で単一トップを確定し、型・クロック・駆動元・検査対象を検査します。未対応の仮定やプロパティを黙って落とさないようにします。信号はトップ本体の宣言だけを名前で引きます。 |
| `value`、`eval` | 現在は信号名と時点ごとに Z3 の Bool を生成します。未初期化状態は自由です。X/Z リテラルは拒否します。 |
| `lower`、`transition` | 右辺は全て更新前の値です。ガード付き代入を記述順に合成し、代入されない状態を保持します。複数プロセスからの駆動は拒否します。 |
| `property`、`holds` | 同周期と次周期の含意を区別します。`$past(x)` は次周期含意の後件だけで許可し、時点0の過去を作りません。 |
| `run`、`trace` | 仮定の充足性を時点ごとに調べ、各目標を個別に問い合わせます。早い反例は後続の経路消失でも保持します。 |

検査の深さは2〜256サンプルです。`report.json` の `schema` は `kirimasim-formal/1`、`backend` は `native` です。`sample` は0始まり、`trace` はその時点までの入力と状態を含みます。未達の cover は個別に `NOT_REACHED` とし、全体は未決着にします。終了値の対応表は README にあります。

## P2 の推奨順序と合格条件

1. **型と出力形式を先に決める。** 幅、符号、宣言の左右の添字を持ち、slang の暗黙変換を保持します。Bool と幅1の BitVec の境界を明示します。多ビットの JSON 表現は共通テスト担当と決め、既存スカラーの0と1を引き続き読めることを確認します。
2. **最小の算術試験を通す。** 幅2の加算器で全16入力対と桁あふれを検査します。同期カウンターではリセット、保持、3から0への折返し、誤実装での最初の違反位置を独立の期待値と照合します。比較、符号拡張、固定部分選択を順に追加します。
3. **FIFO 制御に広げる。** 段数1と3で占有数、空・満杯、同時要求、再リセットを検査します。非ゼロ下限と昇順の選択、部分書込みの優先順位は個別に試験します。データ配列と非有界証明は後続です。
4. **回帰を確認する。** 既存23項目を保持し、[共通テスト](https://github.com/kurochan001/kirimasim-formal-tests) で既存42実行の判断が変わらないことを確認します。試験を追加したときは既存分と追加分を分けて報告します。

移植元と変換の誤りを共有しないよう、他方式の判定結果だけで期待値を決めず、仕様、独立列挙、kirimasim の再生で照合します。上流や他リポジトリのソース、非公開の回帰データはこの実装に取り込みません。
