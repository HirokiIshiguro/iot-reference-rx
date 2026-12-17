# CI/CD 運用

この repo の CI は、3 種類の基板（RX72N・RX65N・RX671）に実際にファームウェアを書き込み、AWS IoT Core へつないで 45 通りの試験を自動で行います。

- 試験は 45 通りです。基板 3 種 × TLS の実装 2 種（software と TSIP）× TLS 1.2 / 1.3 × 機能 3 種（MQTT・OTA・Fleet Provisioning）の 36 通りと、OTA で不正な署名の更新を拒否する 6 通り、OTA で正しく動かない新しい版から元の版に戻る 3 通り（基板 3 種 × TLS の実装 2 種）です。
- pipeline を手動で起動する時に、変数で実行する試験を選びます。何も選ばなければ、CI のスクリプトの単体試験だけが動きます。基板は使いません。
- 全体は親 pipeline と子 pipeline の 2 段です。親が子の定義を作って起動し、子がビルド、基板の試験、通信速度の測定、後処理を行います。
- 基板は 1 枚ずつ専用に使います。同じ基板の試験は同時に 1 本しか動きません。
- AWS に作った試験用の資源は、試験が終わるたびに削除します。

[全 36 試験が 1 本の pipeline で合格した実績](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/17168)があります。

## 流れ

利用側と一緒に CI を実行する場合は、Draft MR の説明に `<!-- manual-ci -->` を入れると MR 作成時と更新時の自動実行を省けます。対象のブランチで `PROFILE=build` を手動で実行し、合格を確認してから Draft を外します。通常の MR にはこの指定は適用されません。

```mermaid
flowchart LR
    subgraph PARENT["親 pipeline"]
        P["plan<br/>子の定義を作る"] --> R["run<br/>子を起動する"]
    end
    subgraph CHILD["子 pipeline"]
        CH["check<br/>単体試験"]
        B["build<br/>同時に 5 本まで"]
        T["基板の試験<br/>書込み・設定<br/>・観測・後処理"]
        S["sweep<br/>AWS の試験用資源の削除"]
        C["collect results<br/>結果の保存"]
        M["通信速度の測定"] --> D["測定結果の記録"]
        B --> M
        B --> T --> S --> C
        D --> C
    end
    R --> CH
    R --> B
```

- `plan`: 変数を読み、実行する試験を決めて、子 pipeline の定義（`child-pipeline.yml`）と選択の記録（`plan.json`）を作ります。選択が不正なら、理由を出して止まります。
- `run`: 子 pipeline を起動し、終わるまで待ちます。子の成否が親の成否になります。
- `check`: CI のスクリプトの単体試験を build と並行して実行します。基板の試験はこのジョブの終了を待たずに開始できます。
- `build`: Windows の build 用 runner で、試験に必要なファームウェアを作ります。
- 基板の試験: 基板につないだ Raspberry Pi の runner で、1 試験につき 1 job が動きます。
- `sweep`: 基板の試験が成功しても失敗しても、取り消されても動き、AWS に残った試験用の thing を削除します。
- `collect results`: `PROFILE=full` で全試験を実行した時に、`sweep` と EC2 の停止の後で、結果を 1 つにまとめて保存します（[試験結果のページ](#試験結果のページ)）。

## 試験の一覧

試験の名前は `<基板>:<backend>:<tls>:<feature>` の形です。例は `rx72n:sw:tls12:mqtt` です。45 試験の番号・名前・確かめる事・合否の基準は、[試験仕様](../test-specification.md)にあります。

- 一覧の正本は [`tools/ci/tests.json`](../../tools/ci/tests.json) で、`python3 tools/ci/rxci.py list` で番号と名前を確かめられます。
- `PROFILE=smoke` で実行するのは、各基板の `sw:tls12:mqtt` の 3 試験です（`tests.json` の `smoke`）。

### RX72N で LAN 切断後の MQTT 再接続を試す

`PROFILE=full`、`TEST=^rx72n:sw:tls12:reconnect$` を指定し、`BOARD`・`BACKEND`・`TLS`・`FEATURE` は `all` のままにします。ビルドだけなら同じ `TEST` で `PROFILE=build` を選びます。この試験は通常の 36 試験には含みません。

`build rx72n/software/reconnect` だけが `RXCI_RX72N_RECONNECT` を定義します。通常版と同じ方法で基板に認証情報を設定し、主接続の TLS 1.2 と MQTT の再接続を確認します。別の TLS 接続のログを数えないよう、試験版では第 2 接続を起動しません。

`rx72n:sw:tls12:reconnect` は、初回の DHCP・TLS・MQTT 接続と購読の後、QoS 1 で送ったメッセージの PUBACK と同じトピックへの折り返しを確認します。次に PHY を約 20 秒停止し、ネットワークと MQTT の切断、PHY の復帰、DHCP の再取得、TLS と MQTT の再接続、新しいメッセージの送受信を 3 回確認します。起動ごとの乱数と回数でメッセージを識別します。途中の再起動や記録の不足は不合格です。`out/logs/observe.log` の `RX263` の行に経過が残ります。終了時は基板をリセット状態に戻します。

## pipeline を手動で起動する時の変数

**Build > Pipelines > New pipeline** の画面に、次の変数が既定の値つきで出ます。値はプルダウンで選びます。定義は [`.gitlab-ci.yml`](../../.gitlab-ci.yml) の `variables` です。

| 変数 | 既定 | 選べる値 | 意味 |
|---|---|---|---|
| `PROFILE` | `check` | `check` / `build` / `smoke` / `full` / `benchmark` / `doctor` | どこまで実行するか |
| `BOARD` | `all` | `all` / `rx72n` / `rx65n` / `rx671` | 試験する基板（`PROFILE=benchmark` では、ベンチマークを実行する基板） |
| `BACKEND` | `all` | `all` / `sw` / `tsip` | TLS の実装 |
| `TLS` | `all` | `all` / `tls12` / `tls13` | TLS の版 |
| `FEATURE` | `all` | `all` / `mqtt` / `ota` / `fleet` / `ota-reject` / `ota-rollback` | 試験の種類 |
| `REPEAT` | `1` | `1` / `2` / `3` / `5` / `10` | 選んだ各試験を何回実行するか。1 回ごとに 1 job |
| `REBUILD` | `false` | `false` / `true` | `true`: すべてのファームウェアを作り直す。`false`: 入力が同じ build を再利用する |
| `BENCHMARK` | `true` | `true` / `false` | `true`: `PROFILE=full` で、選んだ基板の速度のベンチマークも実行する（`BACKEND`・`TLS`・`FEATURE` が `all` で `TEST` が空の時だけ）。`false`: 試験だけ |
| `TEST` | 空 | 正規表現 | 上の 4 つの選択で書けない選び方のためだけに使う。試験の名前に対する正規表現 |
| `TEST_COMMIT` | 空 | commit（40 桁） | この pipeline で試験する commit。pipeline の commit と違う時は、`plan` が止まる。`full-test` を使う時に指定する |

`PROFILE` の意味は次のとおりです。

| `PROFILE` | 動くもの |
|---|---|
| `check` | 単体試験だけ（基板も build も使わない） |
| `build` | 単体試験と、試験用ファームウェアのビルド（ベンチマークと実機試験は対象外） |
| `smoke` | 単体試験、3 試験に必要な build、基板の 3 試験（各基板の `sw:tls12:mqtt`）、`sweep` |
| `full` | 単体試験、選んだ試験に必要なビルド、基板の試験。基板単位で全試験を選ぶと、既定では同じ子パイプラインで[通信速度](#ベンチマークの-project)も測定する。測定ジョブは必要なビルドと対向の準備が済むと実行できる。基板の試験と測定は同じ基板を同時に使わない |
| `benchmark` | 単体試験と、ベンチマーク用およびその共用成果物のビルド、速度の計測。基板は `BOARD` で選ぶ |
| `doctor` | 各 runner で必要なソフトウェアと Python module が利用できるか、AWS へのアクセス権があるかを表示する。基板を操作せず、AWS の資源も変えない |

### 目的ごとの変数の値と、動く job

| 目的 | `PROFILE` | 他の変数 | 動く job |
|---|---|---|---|
| CI のスクリプトの単体試験だけ | `check` | なし | `check` |
| 基板なしで試験用ファームウェアをビルド | `build` | なし | `check`、試験用 31 種類と互換方式の試作 1 種類の build |
| 基板で少数の試験 | `smoke` | なし | `check`、build 5 本、基板の 3 試験、`sweep` |
| 基板ですべての試験 | `full` | なし | `check`、試験用 31 種類のビルド、基板の 45 試験、ベンチマーク用 10 種類のビルドと 72 通りの測定、`sweep` |
| 基板ですべての試験（ベンチマークなし） | `full` | `BENCHMARK=false` | `check`、全 31 種類の build、基板の 45 試験、`sweep` |
| ベンチマークだけ | `benchmark` | `BOARD=rx72n` など | `check`、その基板のベンチマーク |
| 1 つの基板の試験 | `full` | `BOARD=rx671` | `check`、必要な build、その基板の 12 試験、通信速度の測定（`BENCHMARK=false` で省略）、`sweep` |
| 1 種類の試験を全基板で | `full` | `FEATURE=ota`（`BACKEND`・`TLS` も同様） | `check`、必要な build、条件に合う試験、`sweep` |
| 1 つの試験を 3 回 | `full` | `BOARD=rx72n` `BACKEND=sw` `TLS=tls12` `FEATURE=mqtt` `REPEAT=3` | `check`、build 2 本、基板の試験 3 job（`#1`〜`#3`） |
| 4 つの選択で書けない選び方 | `full` | `TEST=^rx72n:(sw\|tsip):tls12:ota$`（4 つの選択は `all` のまま） | `check`、必要な build、名前が一致した試験、`sweep` |
| ファームウェアを作り直して試験 | `full` | `REBUILD=true` | build を再利用せず、すべて作り直す |
| runner の実行環境と AWS のアクセス権を確認する | `doctor` | なし | `check`、runner ごとの `doctor: …` |

- 4 つの選択（`BOARD`・`BACKEND`・`TLS`・`FEATURE`）は、どれも `all` なら制限なし、値を選べばその値の試験だけを実行します。複数の軸を選べば、すべてに合う試験だけです。
- 試験の数は、`BOARD` を 1 つ選ぶと 12、`BACKEND` か `TLS` を 1 つ選ぶと 18、`FEATURE` を 1 つ選ぶと 12 です。

RX72N の TSIP 互換方式（試作）は、4 つの選択を `all` のままにして `TEST=^rx72n:compat:tls12:mqtt$` と指定します。両端の `^` と `$` も必要です。`PROFILE=build` ではこの方式のアプリだけをビルドし、`PROFILE=full` では MQTT の実機試験を行います。

### 止まる組み合わせ

合わない組み合わせは、`plan` が理由を出して止まります。基板や AWS を操作する前に止まるので、試験を実行せずに成功と表示される pipeline は作られません。

| 指定 | 結果 |
|---|---|
| `PROFILE` が表に無い値 | `plan` が止まる |
| `BOARD`・`BACKEND`・`TLS`・`FEATURE` が選べる値に無い | `plan` が止まる |
| `PROFILE` が `full` と `benchmark` 以外で試験を選択（上記の互換方式のビルドを除く） | `plan` が止まる（`PROFILE=full` にするか、選択を戻す） |
| `PROFILE=benchmark` で、`BACKEND`・`TLS`・`FEATURE`・`TEST` を指定 | `plan` が止まる（ベンチマークは基板単位で測定する） |
| `PROFILE=benchmark` で、速度のベンチマークが無い基板を `BOARD` で指定 | `plan` が止まる（何も測らずに成功に見えるのを防ぐ） |
| `TEST` と、`all` 以外の 4 つの選択を同時に指定 | `plan` が止まる |
| `REPEAT` が 2 以上で、`PROFILE` が `full` と `smoke` 以外 | `plan` が止まる |
| `REPEAT` が 1 〜 50 の外 | `plan` が止まる（画面の選択肢は 1・2・3・5・10） |
| `TEST` に一致する試験が無い | `plan` が止まる |
| `TEST_COMMIT` が pipeline の commit と違う | `plan` が止まる |
| 古い CI の実行時の変数（`PIPELINE_PROFILE`、`RX72N_TEST_SCOPE`、`RUN_RX_IDT` など）を指定 | `plan` が止まる（変数の名前を出す） |

## 起動元ごとの動き

[`.gitlab-ci.yml`](../../.gitlab-ci.yml) の `workflow` の rules で起動元ごとの既定値を指定します。

| 起動元 | `PROFILE` | 備考 |
|---|---|---|
| merge request を開いている branch への push | pipeline を作らない | merge request の pipeline だけが動く |
| merge request の pipeline | `build` | 基板は使わない |
| 既定の branch（`main`）への push | `smoke` | 基板の 3 試験 |
| merge request を開いていない branch への push | `check`（画面の既定） | 単体試験だけ |
| schedule | `full`（`REBUILD=true`） | 新しい commit が追加されても取り消さない |
| 手動で起動する（web）・API | 選んだ値（既定は `check`） | 新しい commit が追加されても取り消さない |
| tag | `check` | 下の注を参照 |

- tag の行は、`workflow` の rules から読み取った結果です。tag の pipeline では `CI_COMMIT_BRANCH` が空なので、どの rule にも一致せず、最後の「どれにも当たらない場合」の rule（`when: always`）で `variables` の既定（`PROFILE=check`）になります。tag を実際に push して確かめてはいません。
- この project には保護された tag が無いので、tag の pipeline には保護された変数 `AWS_ROLE_ARN` が渡りません。tag の pipeline で基板の試験は動かせません。リリースの時は、`main` で `PROFILE=full` を実行して試験に合格した commit に tag を付けます。
- 「取り消さない」は、`workflow` の `auto_cancel: on_new_commit: none` です。人や schedule が起動した実機の試験を、次の push が止めないためです。この時、子 pipeline にも同じ指定（内部の変数 `KEEP=true`）が渡ります。それ以外の pipeline では、新しい commit が追加されると、古い pipeline の単体試験と build が取り消されます。基板を使用中の試験 job は、取り消しの対象になりません。
- AWS を使う試験は、保護された変数 `AWS_ROLE_ARN` を使います。保護されていない branch の pipeline では、この変数が渡らず、AWS を使う job は理由を出して止まります（`rxci.py` のエラー文による）。作業用の branch の commit は、次の節の `full-test` で試験します。

### Developer の権限で、マージの前に全試験を実行する

branch `full-test` は、Developer が push と pipeline の起動をできる、保護された branch です。AWS を使う試験を、作業用の branch を保護せずに実行できます。

1. 試験する commit を `full-test` に push します。`full-test` の前の内容は残しません。

   ```sh
   git push --force -o ci.skip origin <commit>:refs/heads/full-test
   ```

2. `full-test` を選んで pipeline を起動します。試験を選ぶ変数（例: `PROFILE=full`、`BOARD=rx671`）のほかに、`TEST_COMMIT` に試験する commit（40 桁）を指定します。push の後に別の人が `full-test` を更新していた場合は、`plan` が止まり、試験は始まりません。

起動した後に `full-test` を別の commit に更新しても、実行中の試験は元の commit のまま続きます。`main` の pipeline は、Developer では再実行できません。`main` の commit を試験し直す時も、同じ手順で `full-test` を使います。

以降は基本的にAI向けの網羅的資料です。人間が読む必要はありません。
内容を確認したい場合は、最初にAIへ要約を依頼してください。

---

## スクリプトと file の役割

CI の定義とスクリプトは、次の file に分かれています。何を実行するかを決めるのは `tests.json` だけです。

| file | 役割 |
|---|---|
| [`.gitlab-ci.yml`](../../.gitlab-ci.yml) | 既定の範囲を決め、子 pipeline を 1 本起動する。`plan` と `run` の 2 job だけを持つ |
| [`tools/ci/rxci.py`](../../tools/ci/rxci.py) | 入口。`plan`（子 pipeline の定義を書く）、`list`、`check`（スクリプトの単体試験）、`doctor`、`build`、`test`、`finish`（試験 job の `after_script`）、`sweep` の各 command を持つ |
| [`tools/ci/rxci_build.py`](../../tools/ci/rxci_build.py) | Windows の runner でのファームウェアの build と、build の再利用 |
| [`tools/ci/rxci_process.py`](../../tools/ci/rxci_process.py) | ビルドとベンチマークのコマンドの実行。Windows では、進まなくなった build を止め、終了時に孫のプロセスまで終了する。Linux では、UART のログをメモリに書いてからコピーする |
| [`tools/ci/rxci_board.py`](../../tools/ci/rxci_board.py) | 基板につないだ runner での、1 試験の流れ（排他・書き込み・設定・観測・後処理） |
| [`tools/ci/rxci_aws.py`](../../tools/ci/rxci_aws.py) | AWS の試験用資源の作成と削除 |
| [`tools/ci/tests.json`](../../tools/ci/tests.json) | 試験の一覧（軸の値・テスト番号・実装済みの試験・smoke の試験）、ベンチマークの project（`benchmarks`）、基板ごとの設定、runner の tag、build の同時数 |

- 子 pipeline の stage は `check`・`build`・`test`・`cleanup` です。試験 job は、必要な build job だけを `needs` で待ちます。
- AWS の API へは、GitLab が job ごとに発行する ID token（OIDC）で入ります。使う role は、保護された group 変数 `AWS_ROLE_ARN` で指定します。共通の設定は[ハードウェア構成の台帳](https://gitlab.saffti.jp/oss/infra/hardware-config/-/blob/main/docs/ci-variables.md)にあります。
- AWS の STS は、ID token を確かめる鍵を、その都度 GitLab から取ります。GitLab の応答が遅くて STS が鍵を取れなかった時（`IDPCommunicationError`、または `InvalidIdentityToken` の「Couldn't retrieve verification key」）だけ、job は 20 秒おきに最大 7 回まで再試行し、再試行するたびにログを 1 行出力します。token や role の誤りでは再試行しません。
- 基板側のスクリプトは、仮想環境を runner の利用者ごとに作って使います。仮想環境は [`tools/ci/requirements.txt`](../../tools/ci/requirements.txt) が変わった時だけ作り直します。
- 単体試験は、`check` job が 2 つに分けて実行します。CI 自身の試験は `python3 -m unittest discover -s tools/ci -p 'test_rxci*.py'`、CI が起動するスクリプトの試験は `python3 tools/ci/rxci.py check` です。後者は `tools/ci/tests/` のうち submodule が要らない物で、一覧は `rxci.py` の `CHECK_TESTS` にあります。

### 試験を追加する時の変更箇所

1. [`tools/ci/tests.json`](../../tools/ci/tests.json) の `axes` に値を追加する（新しい基板なら `boards` に、基板の設定・runner の tag・`resource_group` も追加する）。試験の名前は、4 つの軸の組み合わせから自動で作られます。テスト番号は、同じ file の `ids` に手動で追加します。番号の決め方は[機能仕様書のテスト番号の体系](../architecture.md#23-テスト番号の体系)にあり、正式にした番号は変えません。`ids` に番号の無い試験があると、`plan` が止まります。
2. 同じ file の `ready` に、実装した試験の名前を追加する。`ready` に無い試験は、選んでも実行されず、`plan` の表示に `todo` と出ます。選んだ試験がすべて `ready` に無いと、`plan` が止まります。
3. 必要なら `smoke` に追加する。
4. [`tools/ci/rxci_board.py`](../../tools/ci/rxci_board.py) の `RECIPES` に、（基板, 機能）の流れを追加する。
5. build が新しいなら、[`tools/ci/rxci_build.py`](../../tools/ci/rxci_build.py) に build の流れを追加する。
6. [`.gitlab-ci.yml`](../../.gitlab-ci.yml) の選択肢（`options`）も、軸の値と同じにする。単体試験が、この 2 つの一致を確かめます。
7. [試験仕様](../test-specification.md)の一覧に試験とその合否の基準を追加し、この文書の「目的ごとの変数」の数を合わせる。

## ベンチマークの project

### 今の動き

[`tools/ci/tests.json`](../../tools/ci/tests.json) の `benchmarks` に、ビルドごとの project、固定コミット、BENCH 番号を置きます。測定結果は [試験仕様の「試験結果の置き場」](../test-specification.md#試験結果の置き場)を参照してください。

### 組み直す時の決まり

測定項目とビルドの対応は、[試験仕様の「ベンチマークのビルドの単位」](../test-specification.md#ベンチマークのビルドの単位)に従います。

1. ベンチマークのビルドは親の子パイプラインに置き、親と同じ `windows-ccrx-build-1`〜`-5` の枠で動かします。ビルド用 Runner で親と依存を一度だけ取り出し、各ベンチマークのビルドはその複製を使います。依存の取得範囲は親のビルドと同じです。旧 FreeRTOS の 2 ツリーは直下だけ取得します。Git の `update=none` が設定された子 submodule は除外し、必要な submodule の未初期化やコミットの不一致はパスをログに出します。
2. 基板の試験と同じ資源グループと基板の lock を使います。一つのファームウェアを書き込んだ後、そのファームウェアで測れる条件を続けて測ります。
3. 結果は BENCH 番号と software・TSIP の組ごとに 1 件残します。同じ組を別の project で比較する場合は `benchmark_project_id` で区別し、比較用の記録に `comparison_only` を付けます。速度は kbps で記録します。146 の TCP の 1 接続は `device_payload_bps` を 1,000 で割り、小数部を切り捨てます。ベンチマークのビルドとコミット、親のコミット、子パイプライン番号も記録します。2 本の条件は合計の速度と公平さを同じ記録に入れます。

ベンチマークは、同じ子パイプラインで親が作った `<基板>/common` のプロビジョナーと署名者の公開物を使います。RX72N と RX65N のブートローダーは親の `<基板>/software/app`、RX671 は `rx671/common` から取ります。ベンチマークのビルド・書き込みに使う親のコミットは、共用成果物を作った親のコミットと照合します。ビルドの後にも照合し、ベンチマークの project のスクリプトが途中でソースを別のコミットへ変えた時は、ジョブを失敗させます。

### 夜の定期実行

`PROFILE=full` の通信速度ベンチマークは、`comparison_only: true` の登録を除く 10 ビルドで 72 通りを測ります。190 の TSIP はこの範囲に含みます。190 の `software-throughput` で 178 の BENCH-09〜12 と比較する場合は、`PROFILE=benchmark` で RX72N を選びます。190 の再開と 0-RTT、234 の Cellular ドライバの試験はそれぞれの project で続けます。

178 の UART 観測時間は、固定したベンチマークの単独通信と 2 本同時通信のステップ数、ビルドの記録にある試行回数、ファームウェアの I/O 待ち時間と静穏時間から計算します。現在は 3,437 秒です。観測プロセスの終了待ちはさらに 10 秒取り、実機ジョブの 135 分の実行枠に収めます。

ビルド 5 枠は一台の Windows Runner 上の実行枠です。共用ソースは子パイプライン番号ごとに同じディスクに置き、枠 2〜5 のビルドからも読み出します。共用ソースの取得と削除は枠 1 で実行し、依存の取得や削除を含めて同時に動く Windows ジョブを 5 本以内にします。各ジョブは共用ソースの複製を編集します。別の Windows 機でビルドする構成を採る場合は、先にソースの渡し方を決めます。

221 の `lanbench-tls12` での 1 接続の TCP・TLS 1.2 の速度下限は、この無線 LAN の設備で 212 と同じ考え方にそろえ、親では 22 Mbps とします。有効な測定の値は下限に届かなくても記録します。実機ジョブで値を採取し、記録ジョブは成果物を書いてから下限の判定を返します。2 本の合計速度と公平さは単独 CI の判定を使います。`lanbench-tls13` には親でこの 22 Mbps の下限を適用しません。

221 の `lanbench-tls12` と `lanbench-tls13` は、それぞれ枠 4 と枠 5 で、同じ枠の親のビルドが終わってからビルドします。実機ジョブは基板の試験と同じ `board-rx671` を使います。

146 の EC2 対向は親と同じ /oss 共通の OIDC ロールで起動し、子パイプライン番号で追跡して終了処理で破棄します。対向の接続情報と計測用ファームウェアの成果物はジョブ間で渡します。計測結果として公開するのは BENCH 番号・数値・単位・ビルドと実行の識別情報です。 実機ジョブは成否にかかわらず `measurement/diagnostics/` を保存します。秘密鍵、パスワード、トークン、Wi-Fi のパスフレーズなど、認証に使える値を伏せます。時刻、計測のステップ、結果、エラーと、IP・MAC・接続先・機器識別子は診断に残します。失敗時は伏せた後の末尾をジョブのログにも出します。元のログと集計は、基板の既存 File 変数で暗号化できる場合に `diagnostics.zip.enc` に入れます。復号には `tools/ci/protect_secret_artifact.py decrypt`、`--context benchmark-measurement`、`--secret-env` を使います。変数名は RX72N では `AWS_PRIVATE_KEY_RX72N_02`、RX671 では `RX671_EK_AWS_IOT_PRIVATE_KEY_PEM` です。RX671 の計測用ファームウェアは、親と同じ仕組みで暗号化して渡します。

146 の EC2 対向を停止するジョブは、後続の計測が使う対向を先に止めないよう、`cleanup` ステージの順序で前のステージの完了を待ちます。計測が失敗またはスキップされた場合も終了処理は実行します。[GitLab #496174](https://gitlab.com/gitlab-org/gitlab/-/issues/496174)

146 の TSIP で共有する EC2 対向は RPi #4 の `start TSIP benchmark peer` で起動します。CA は RPi #4 の `/etc/lanbench-ca` の `rootca.crt` と `rootca.key` です。場所は `tools/ci/rxci.py` がジョブの変数 `LANBENCH_CA_DIR` で渡すので、起動時の指定は要りません。
CA 秘密鍵は RPi #4 に置き、EC2 の user-data に渡すのは発行した短期サーバー証明書とその秘密鍵だけです。

| 対象 | 変数名 | 定義元と親のジョブでの利用 |
|---|---|---|
| 178 | — | 固定したベンチマークと親の設定を使用 |
| 142 | `AWS_IOT_CLIENT_CERT_PEM_RX72N_EK2_FILE` | /oss の台帳にある File 変数。親も同じ名前を参照 |
| 142・190 | `RENESAS_RX72N_SECURITY_IP_PROVISION_BLOB_TLS_ROOT_SIGNER_RSA2048_PUBLIC_HEX`、`RENESAS_RX72N_SECURITY_IP_PROVISION_BLOB_TLS_CLIENT_RSA2048_PUBLIC_HEX`、`RENESAS_RX72N_SECURITY_IP_PROVISION_BLOB_TLS_CLIENT_RSA2048_PRIVATE_HEX` | TSIP の実行時の入力。親の TSIP 試験も同じ名前を参照 |
| 146 | `AWS_ROLE_ARN`、`GITLAB_OIDC_TOKEN` | 前者は /oss の保護変数。後者はジョブが発行。ロールの EC2・SSM 権限は実行時に確認 |
| 212・221 | `SAFFTI_001_WIFI_SSID`、`SAFFTI_001_WIFI_PASSPHRASE`、`RX671_EK_AWS_IOT_PRIVATE_KEY_PEM` | Wi-Fi は /oss 共用。File 変数は親がファームウェア暗号化に既に使う |
| 221 | `RENESAS_RX671_SECURITY_IP_PROVISION_BLOB_TLS_ROOT_SIGNER_RSA2048_PUBLIC_HEX`、`RENESAS_RX671_SECURITY_IP_PROVISION_BLOB_TLS_CLIENT_RSA2048_PUBLIC_HEX`、`RENESAS_RX671_SECURITY_IP_PROVISION_BLOB_TLS_CLIENT_RSA2048_PRIVATE_HEX` | TSIP の実行時の入力。親の TSIP 試験で参照する名前と同じ |
| 221 の TLS | `RX671_TSIP_LANBENCH_CLIENT_CERT_PEM` | RX671 の TSIP の測定ジョブに必要な File 変数。`lanbench-tls12` と `lanbench-tls13` で使用 |

[変数台帳](https://gitlab.saffti.jp/oss/infra/hardware-config/-/blob/main/docs/ci-variables.md)

## build

- build は `build <基板>/<名前>` という名前の job です。`<名前>` は `common`（基板ごとに commit に 1 つ。provisioner の image と署名者の証明書・公開鍵。RX671 は boot loader も）、`software/app`・`software/fleet`・`software/ota`、`tsip-<tls>/<種類>` のように決まります。
- RX72N と RX65N の software は、1 つの build が TLS 1.2 と 1.3 の両方に使えます。TSIP は TLS の版を build に含めるので、`tsip-tls12` と `tsip-tls13` に分かれます。RX671 は software も TLS の版ごとです（`tests.json` の `software_build_per_tls`）。
- OTA の試験は、通常のアプリと、版を上げた更新用のファームウェアの両方が要ります。RX671 の OTA は、provisioner・boot loader・基準のアプリ・更新用のファームウェアを 1 つの build にまとめます。
- RX671 の MQTT は、専用の build を持ちません。OTA の成果物一式（`software-<tls>/ota`・`tsip-<tls>/ota`）に入っている基準のアプリを使います。
- build の同時数は 5 本です（`tests.json` の `build_lanes`）。build を `resource_group`（`windows-ccrx-build-1`〜`-5`）に振り分けて、pipeline をまたいでも 5 本を超えないようにします。
- 親のビルドは、使わない submodule（`rx-driver-package`、`coreHTTP`、`coreSNTP`、`Device-Defender`、`Device-Shadow`、`SigV4`、`Test/` の 2 つ）を取得しません（`rxci_build.py` の `UNUSED_DEPENDENCIES`）。ベンチマーク用のソースには含めます。
- 集計ツールの `tools/qc-evidence` は、`check` job だけが取得します。`.gitmodules` に `update = none` と書いてあるので、親のビルドもベンチマークも取得しません。取得する時は `git submodule update --init --checkout tools/qc-evidence` を実行します。
- 進んでいる build は、時間がかかっても止めません（[#305](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/305)）。PC の負荷が高いと、同じ build に何倍もの時間がかかるためです。
  - コマンドと、そこから起動した全部のプロセスを合わせて、読み書きが 1 回も無く、CPU 時間もほとんど増えない状態が 45 分続いたら、止まったと判断して終了します（[`rxci_process.py`](../../tools/ci/rxci_process.py)）。45 分は、[仮想メモリの空きを待つ時間](#windows-runner-の仮想メモリ)（最長 30 分）より長くした値です。
  - job の上限（240 分）は、同じ処理を無限に繰り返す build のためだけにあります。
  - build のスクリプトの時間の上限（`-E2StudioTimeoutSeconds` など）は、手元で実行する時だけ有効です。
- build は、Windows の「通常以下」の優先度で動かします。基板への書き込みやシリアルの受信のように待てない処理と、PC の利用者の操作を先に動かすためです。
- build の artifact は `out/<build の名前>/` で、3 日間残ります。

### Windows Runner のディスク容量

- 最初に Windows Runner で作業場を回収します。ビルドと共用ソースの取得は、その後で空き容量を測ります。作業場またはチェックアウトのドライブで空きが 50 GB 未満なら、依存の取得や e² studio の起動前に、ドライブと空き容量をジョブのログに出して停止します。
- 作業場、ジョブごとの一時フォルダ（`rxci-<ジョブ番号>-temp`）、build の再利用先（`rxci-build-cache`）は、Windows Runner の `builds_dir` の下の `C:\b\ws` に置きます（`tests.json` の `workspace_root`）。`C:\b\ws` は、無ければ最初のジョブが作ります。`C:\b\tmp`（`temp_root`）も回収の対象です。
- 以前は Codex の作業フォルダの `C:\ai\codex\ws`・`C:\ai\codex\tmp` を使っていました。そこは回収の対象に残し、CI の名前に一致する残り（以前の `rxci-build-cache` を含む）だけを削除します。ほかのファイルとフォルダには触れません。CI の残りが無くなったら、この回収を外します（[#270](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/270)）。
- 各ビルドは、作業場と一時フォルダをジョブ番号入りの名前で作ります。終了時は、読み取り専用のファイルも含めて、そのジョブの作業場だけを削除します。ビルド・回収・Windows の診断ジョブのチェックアウト先は、成果物の転送後に Runner が削除します。
- Git Bash の `/tmp` が指しているフォルダと、それを含むフォルダは、終了時にも回収でも削除しません。Git Bash は、同じ利用者の Git Bash のプロセスが 1 つも動いていない時に起動した最初のプロセスの TEMP を `/tmp` にし、Git Bash のプロセスが 1 つでも動いている間は変えません。ジョブの中で最初の Git Bash が起動すると、ジョブの一時フォルダを削除した後も `/tmp` がそこを指したまま残り、Git Bash を起動するたびに `could not find /tmp` の警告が出ます。`/tmp` の行き先は `cygpath -w /tmp` で調べ、`/tmp` がほかを指すようになった後の回収で削除します（[#272](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/272)）。
- 取消しや Runner の停止で残った作業場は、ジョブ専用の名前に一致し、配下のファイルとフォルダの作成・更新のうち、最も新しい時刻から 6 時間以上経っている場合に回収します。コピー元の更新時刻が引き継がれても、コピー直後の作業場は回収しません。共用ソースは子パイプラインごとに保持し、`retire benchmark sources` で削除します。このジョブは、前の段の失敗でビルドが skipped になっても、ほかのビルドがソースを写す前に動かないよう、needs を使わずに `cleanup` ステージの順序で前のステージの完了を待ちます（[GitLab #496174](https://gitlab.com/gitlab-org/gitlab/-/issues/496174)）。Runner のチェックアウトは、後続のジョブも同じ場所を使うため、この回収の対象から外します。

### 依存する submodule の取得

build は毎回新しく clone するので、前のジョブの submodule は残りません。以前は、1 つの build が、直下の 44 個と入れ子の最大 38 個を、毎回 GitHub と GitLab から取得していました。回線や相手の一時的な異常で不合格になりやすいので、1 台の Runner で 1 回だけ取得して使い回します（[#306](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/306)、[`rxci_sources.py`](../../tools/ci/rxci_sources.py)）。

1. Runner の `C:\b\ws\rxci-sources` に、submodule の URL ごとに bare リポジトリを置きます。
2. 固定された commit がそこに無い時だけ、元のサーバから取得します。複数のジョブが同時に始まっても、取得するのは 1 つのジョブだけで、ほかは終わるまで待ちます。
3. Git の設定（`url.<場所>.insteadOf`）を環境変数で渡し、submodule をそこから clone します。入れ子の submodule と、ビルドのスクリプトの中の取得も同じです。

- `origin` の URL にジョブの認証情報が入っていても、submodule の URL からは除きます。保存先の名前、ジョブのログ、手順 3 の環境変数には入りません。サーバへの認証には、Runner の設定ファイル（`include.path`）を使います。
- 取得に失敗したら、Git のエラーをジョブのログに出して失敗します。自動でのやり直しはしません。
- サーバが応答しなくなり、取得が 45 分進まなければ、build と同じ判定で終了して失敗します。待っていたほかのジョブは、その後で取得を始めます。
- フォルダが壊れた時は、build が動いていない時に `C:\b\ws\rxci-sources` を削除します。次の build が取得し直します。大きさは約 210 MB です（ベンチマークを実行すると、`rx-driver-package` などが加わります）。

### Windows Runner の仮想メモリ

build が重なると、PC の仮想メモリが足りなくなり、e² studio が起動の直後に終了することがあります（[#304](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/304)）。これを防ぐため、CI の build は、e² studio を次の順番で始めます（[`tools/rx_e2studio_cli.ps1`](../../tools/rx_e2studio_cli.ps1)）。

1. ほかの build が e² studio を起動している間は、終わるまで待ちます。
2. 確保できる仮想メモリの残りが 6 GB より少なければ、増えるまで待ちます。6 GB は、1 本の build が使う量（e² studio の 1.5 GB とリンクの 2.1 GB）に、動いているほかの build のリンクの分を加えた値です。
3. e² studio を起動し、10 秒後に次の build に順番を渡します。

- e² studio の Java のヒープは、2 GB までにします（環境変数 `JAVA_TOOL_OPTIONS` の `-Xmx2g`）。上限が無いと、起動の直後に 1 本で最大 4.3 GB を使います。手元のビルドにも効きます。
- 待つ時間は、e² studio の起動 1 回につき、1 と 2 を合わせて最長 30 分です。過ぎると、残りの量をジョブのログに出して失敗します。
- メモリ不足で e² studio が終わった時は、`e2studio-cli ran out of memory` と終了コードをジョブのログに出します。自動でのやり直しはしません。
- 順番は、同じ PC で動くすべての pipeline で共通です。手元のビルドは待ちません。ベンチマークの project が自分のスクリプトで行うビルドは、対象外です。

### build の再利用

試験用のビルドで入力が同じなら、既存のビルド成果物を再利用します。ベンチマークと共用するビルドは毎回作り直します。

- 入力は、commit に入っているファイル（依存する submodule は固定された commit で）、build の名前、`tests.json` の基板の設定、e² studio の command line の場所です。文書（`docs/`・`*.md`）、`.gitlab-ci.yml`、試験や基板側のスクリプト、ほかの基板の `Projects/` のフォルダなど、ビルド結果に影響しないファイルは入力に数えません。`tools/ci/` にファイルを追加した時は、`rxci_build.py` の `NOT_BUILD_INPUTS` か、`test_rxci_build_cache.py` の `CI_BUILD_INPUTS` に入れます。
- 再利用するビルド成果物は、build 用 runner の `C:\b\ws\rxci-build-cache` に、入力から作った名前で置きます。読み込み・書き込み・削除を排他し、最後に使った時刻が新しい順に最大 80 件、合計 2 GB まで残します。
- 認証情報を含む image（RX671 の `fleet`）は、再利用しません。毎回作り、暗号化して artifact にします。
- `REBUILD=true`、または schedule の pipeline は、再利用せず、作り直して置き換えます。コンパイラや e² studio を同じ場所のまま更新した時は、`REBUILD=true` で 1 回実行します。

## 基板の排他

- 基板ごとに `resource_group`（`board-rx72n`・`board-rx65n`・`board-rx671`）を持ちます。1 枚の基板で同時に動く試験は 1 本だけです。
- `resource_group` は GitLab の中だけの排他です。このため、試験の process は、基板をつないだ Raspberry Pi 上の基板ごとの lock file（`tools/idt/targets.json` の `bench_lock`）も取ります。lock を取れるまで最長 3000 秒待ちます。lock は process が終わると自動で外れます。基板と違う host の runner では、試験は始まりません。
- 試験 job の時間の上限は 90 分です。基板の lock を待つ時間（最長 3000 秒）と、試験そのものの時間（40 分）の和です。ほかの project の job が基板を使っている間の待ちで、試験の時間が減らないようにしています。試験 job は、取り消されない設定（`interruptible: false`）です。

## 基板ごとの試験の流れ

どの試験も、基板の lock を取り、書き込み・設定・観測の順に実行し、最後に後処理を行います。

共通の書き込み（`install`）の手順です。

1. チップ全体を消去する。
2. provisioner を書き、署名者の公開鍵を基板に格納する。
3. boot loader を書く（bank 1 用の boot loader がある基板は、それも書く）。
4. 署名つきのアプリを、boot loader へ UART で送る。

基板ごとの違いです。

| 基板 | 書き込み・設定 | 観測 | AWS 側の資源 |
|---|---|---|---|
| RX72N | 共通の書き込み。UART の CLI で、device の証明書・鍵・接続先を設定する | UART のログで MQTT・Fleet・OTA を観測する | MQTT は固定の thing と証明書。Fleet は claim 証明書で作られた thing を、試験の後で削除。OTA は試験専用の thing を作り、OTA の更新・job・S3 のファイルとともに削除 |
| RX65N | 共通の書き込み。Cellular 用の設定（APN・接続先・証明書）を、専用の設定スクリプトで入れる | UART のログで、Cellular への接続と MQTT・Fleet・OTA を観測する | software の MQTT と OTA は、試験ごとに thing と証明書を作って削除。TSIP の MQTT は固定の thing。TSIP の OTA は、固定の thing の証明書をひも付けた試験専用の thing を作って削除 |
| RX671 | Fleet は、Wi-Fi と AWS の認証情報を build に入れたアプリ（暗号化して受け渡す）を書く。MQTT と OTA は、認証情報を build に入れず、provisioner 経由で基板に入れる | UART のログで、Wi-Fi・MQTT・Fleet・OTA を観測する | software の OTA は、試験ごとに thing と証明書を作って削除。MQTT と TSIP は固定の thing |

TSIP の試験では、次の決まりがあります。

- 秘密鍵は、平文のまま基板に渡しません。TSIP 用に包んだ鍵（wrapped key）を、別の手順で UART から送ります。
- 包んだ鍵は、基板に固定の証明書に結びついています。このため、TSIP の試験は、試験ごとに作った証明書を使えません。基板に固定の thing と証明書（CI 変数）を使います。
- RX671 の MQTT の試験では、専用の build を使わず、OTA 用の成果物一式から起動します。provisioner 経由で Wi-Fi・接続先・固定の証明書・鍵（TSIP は包んだ鍵）を設定し、基準のアプリを書き込んで、MQTT を観測します。

RX671 で認証情報を含むアプリを書き込んだ場合は、試験終了時にアプリの領域を消去します。MQTT と OTA の試験では、data flash に Wi-Fi のパスフレーズと鍵が残るため、試験終了時にチップ全体を消去します。

## AWS の試験用資源と `sweep`

- 試験が作る thing は、名前が `rxci-p<pipeline>-j<job>-<ラベル>` の形で、作成元の pipeline と job が分かります。試験用資源の削除にはこの名前を使うため、取り消された pipeline の分も削除できます。
- `sweep` job は、基板の試験と測定結果の記録の後に動きます（`when: always`）。実行中の pipeline の番号で識別した試験用の thing を、証明書とともに削除します。作成から 6 時間を超えた試験用の thing と証明書も、pipeline にかかわらず削除します。基板の試験を 1 つも含まない pipeline には、この job は入りません。
- Fleet Provisioning で基板が作った thing と証明書は、template の指定に従って命名されます。試験スクリプトは基板から受け取った名前を集計ファイルに記録し、試験の最後に該当する thing と証明書を削除します。
- OTA の更新・job・S3 のファイル・OTA 用の専用の thing は、試験の最後に削除します。名前が `rxci-p` で始まらない資源があるため、`sweep` の対象ではなく、試験が記録した file を元に削除します。
- 試験の process が途中で停止した時（取り消し・時間切れ）は、`after_script`（`rxci.py finish`）が、同じ後処理をやり直します。基板が別の job に使われている時は、基板を操作しません。

## 試験結果のページ

夜の定期実行の結果を 1 つのページにまとめ、GitLab Pages で公開します。CI の成果物は 14〜30 日で消えるので、結果はパッケージレジストリに保存します。

| 処理 | job | 内容 |
|---|---|---|
| 試験ごとの結果を書く | 基板の試験、`check` | `out/results/<テスト番号>.json`（合否、所要時間、不合格の理由、job の URL） |
| 1 つにまとめて保存する | 子 pipeline の `collect results` | パッケージ `test-results`（版は親 pipeline の番号）の `results.json`。`PROFILE=full` で全試験を 1 回ずつ実行した時だけ保存する |
| ページを作って公開する | 親 pipeline の `pages` | 直近 14 回の夜の結果から作る。夜の定期実行の最後と、main へのマージの後に動く。不合格があった日も公開する |
| MR で確認する | 親 pipeline の `preview` | 要求の表やページの処理を変えた MR で、同じページを成果物「Test results」に出す |

- 結果のファイルが無い試験は「未実施」と表示します。ビルドの失敗などで試験が始まらなかった場合です。
- リリースのタグの結果は、タグの commit の結果からパッケージ `test-results-release` に保存し、`releases/<タグ>/` のページに残します。
- 保存とページの作成は、共用の [`tools/qc-evidence`](https://gitlab.saffti.jp/oss/experiment/generic/scripts/python/qc-evidence) が行います。この repo の job とのつなぎは [`tools/ci/rxci_results.py`](../../tools/ci/rxci_results.py) にあります。

## 試験のあとの基板

- 試験後に基板を停止するのが原則です（`park`）。次の試験まで、基板はリセット状態を維持します。
- 例外は RX72N だけです。RX72N は表示があるため、試験のあとも動かしたままにして、人が表示で動きを確かめられるようにします（`tests.json` の `keep_running_after_test`）。
- 試験の process は、終了前に `out/logs/finished` を書きます。この file が無い時だけ、`after_script` が後処理をやり直します。

## 失敗した時に見る file

試験 job の artifact は `out/logs/` に 14 日間残ります。UART を読んでいる間のログは、メモリ上の `/dev/shm` に書き、手順の終了後に `out/logs/` へコピーします。ベンチマークのログも同じです。microSD への書き込みの待ちで、UART の行が欠けるのを防ぐためです。ただし、RX72N のベンチマークのうち 178 と 142 は、それぞれの測定スクリプトが microSD に直接書きます。

| file | 内容 |
|---|---|
| `junit.xml` | 試験の成否と、失敗の理由 1 行（GitLab の画面の Tests に出る） |
| `observe.log` | UART の観測の全文 |
| `uart-download.log` | boot loader へアプリを送った記録 |
| `provision_summary.json`・`fleet_summary.json` | 設定・Fleet の結果の記録 |
| `ota/` | OTA の記録（UART の生ログ `ota_uart_raw.log`、結果 `ota_summary.json`、AWS 側の状態） |
| `provisioner/` | 共通の書き込みで、provisioner が出した記録 |
| `uart.log`・`uart-junit.xml` | RX671 の MQTT の観測 |
| `finished` | 試験プロセスが後処理まで完了したことを示すフラグファイル |

build job の artifact は `out/<build の名前>/` で、`e2studio_build.log`、リンカの map、再利用した build の元の job を書いた `build.json` が入ります。`plan` job の artifact は `child-pipeline.yml` と `plan.json`（選んだ試験と build の一覧）で、14 日間残ります。

- build が失敗した時は、job の log に、リンカの異常を示す行が出ます。
- 子 pipeline が始まらない時は、`plan` job の log に、止まった理由が出ます。

## 使う CI 変数の名前

値は書きません。正本は[ハードウェア構成の台帳（CI 変数）](https://gitlab.saffti.jp/oss/infra/hardware-config/-/blob/main/docs/ci-variables.md)です。この表は、`tests.json` と `tools/ci/rxci*.py` が参照する名前だけを、用途で分けて並べます。

| 用途 | 変数の名前 |
|---|---|
| AWS への入り口 | `AWS_ROLE_ARN`、`AWS_IOT_MQTT_BROKER_ENDPOINT_RX72N_EK2`（TLS 1.2 の接続先。TLS 1.3 の接続先は `tests.json` の `endpoints`） |
| RX72N の device | `AWS_IOT_CLIENT_CERT_PEM_RX72N_EK2_FILE`、`AWS_PRIVATE_KEY_RX72N_02` |
| Fleet Provisioning | `AWS_IOT_FLEET_PROVISIONING_TEMPLATE_OSS`、`AWS_FLEET_CLAIM_CERT_RX72N_02`、`AWS_FLEET_CLAIM_PRIVATE_KEY_RX72N_02` |
| OTA | `AWS_OTA_S3_BUCKET_OSS`、`AWS_OTA_SIGNING_PROFILE_RX72N_02`、`AWS_OTA_SERVICE_ROLE_ARN_OSS` |
| RX65N の TSIP | `AWS_IOT_THING_NAME_CK_RX65N_01` |
| RX671 の認証情報 | `SAFFTI_001_WIFI_SSID`、`SAFFTI_001_WIFI_PASSPHRASE`、`RX671_EK_AWS_IOT_THING_NAME`、`RX671_EK_AWS_IOT_CERT_PEM`、`RX671_EK_AWS_IOT_PRIVATE_KEY_PEM` |
| RX671 の TSIP | `RX671_TSIP_AWS_IOT_THING_NAME`、`RX671_TSIP_LANBENCH_CLIENT_CERT_PEM` |

- 認証情報を含む RX671 のアプリは、build 側と試験側がともに持つ File 型の変数（`AWS_FLEET_CLAIM_PRIVATE_KEY_RX72N_02`）から鍵を導き、アプリを暗号化して受け渡します。
- e² studio の command line の場所は、環境変数 `E2STUDIO_CLI` があればそれを、なければ `tests.json` の `e2studio_cli` を使います。

## 古い CI との関係

この文書は、`PROFILE` を中心にした新しい CI だけを説明します。古い CI の変数（`PIPELINE_PROFILE`、基板ごとの `*_TEST_SCOPE`、`RUN_RX_IDT` など）と job（基板・機能ごとに分かれた `build_…`・`flash_…`・`test_…`）は、この CI にはありません。手動で pipeline を起動する時は、上の変数だけを使います。古い CI の実行時の変数を指定すると、`plan` が変数の名前を出して止まります。警告を出さずに別の範囲の試験を実行しないようにするためです（名前の形は [`tools/ci/rxci.py`](../../tools/ci/rxci.py) の `RETIRED_VARIABLE`）。変更の要約は [Changelog](../../Changelog.md) にあります。

### RX671 TSIP のベンチマークの対向ログ

`rx671:tsip:tls12:lanbench-tls12` と `rx671:tsip:tls13:lanbench-tls13` の UART 観測中に、RPi #2 の `eth0` で lanbenchd（192.168.10.212）の通信を採取する。RX671 の TLS（TCP 5443）は全パケットのヘッダーを残す。平文の TCP（5001）と、ほかの機器の TLS は、接続の開始と終了だけを残す。RX72N の速度測定も同じ lanbenchd を使うので、全部を残すと上限に達する。IP アドレスは DHCP で変わるため、RX671 は MAC アドレス（`34:90:ea:ae:2f:36`）で見分ける。基板を交換した時は、採取スクリプトの値を変える。RPi #1 の Runner から接続し、配線・ネットワーク設定・lanbenchd は操作しない。観測終了で SSH の標準入力を閉じると採取が止まる。対向側にも 360 秒と 16 MiB の上限がある。

`measurement/diagnostics/peer-tcp.tsv` には時刻、送受信元、TCP の seq・ACK・窓などのヘッダー項目を残す。一時 pcap は成果物に含めない。対向に接続できない時、パケットを 1 つも採取できない時、`tshark` での抽出が失敗した時は、理由が `peer-capture.log` に残り、ジョブのログに `WARNING: no usable TCP capture from the lanbenchd peer` と出る。2 台以上の機器が同時に接続していた時は、`WARNING: several clients were connected to the lanbenchd peer at the same time` に続けて、同時に接続していた秒数と IP アドレスを出す。上限に達して採取が途中で止まった時は、`WARNING: the TCP capture ended before the measurement` と出す。どの警告も測定の合否を変えない。

同時の接続の警告は、測定のどこかで重なったことを示す。どの条件の速度に影響したかは、`peer-tcp.tsv` の時刻を測定の時刻と比べて判断する。開始か終了の片方だけが記録にある接続は、採取の最初か最後まで続いたとみなす。平文の TCP の接続が採取の前に始まり、採取の後まで続いた時は検出できない。lanbenchd を使わない Wi-Fi の通信も、この記録には出ない。有線の RX72N と重なった時は、無線の帯域を分け合わない。2026-12-25 の測定では、2 秒重なった `BENCH-01@RX671`（RX671 の TCP の送信）の速度は普段の範囲内だった。

RPi #2 の `/usr/local/libexec/rxci-capture-rx671-peer` は [採取スクリプト](../../tools/ci/capture_rx671_peer.sh) を使う。RPi #1 の GitLab Runner 用 SSH 鍵に送信元の制限を付け、RPi #2 ではこのスクリプトだけを実行できるようにする。接続先のアカウント名は指定せず、Runner を動かしているアカウントと同じ名前で接続する。採取を外す時は、対向の専用公開鍵の行とスクリプト、RPi #1 の専用鍵・ホスト鍵ファイルを戻す。
