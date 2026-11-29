# ハーネス監査の実装状況（2026-11-29）

11 月の監査で提案された変更を、リポジトリから確認できる範囲で追跡する。基準は main の `2e52736`。端末への適用を確認するときは、右欄の手順を使う。

| 対象 | main に入った変更 | 確認方法 |
|---|---|---|
| 指示・スキルの同期 | [#40](https://github.com/maylac/agents-setup/pull/40) | 配置元の checkout から `bash scripts/audit-sync.sh` を実行する。隔離 worktree のパスは実ホームの symlink 先と異なる。 |
| bridge | [#45](https://github.com/maylac/agents-setup/pull/45) が poll のタイムアウト、最終成功時刻、作業ツリーの保持条件を実装。[#50](https://github.com/maylac/agents-setup/pull/50) が doctor のテストを隔離 | `python3 -m unittest discover -s slack-bridge` |
| 心拍・週次報告 | [#42](https://github.com/maylac/agents-setup/pull/42)、[#43](https://github.com/maylac/agents-setup/pull/43)、[#49](https://github.com/maylac/agents-setup/pull/49) | `bash tests/harness-heartbeat.test.sh` と `bash tests/rot-notification-fixture.test.sh`。この 2 テストは心拍と rot 通知を検査する。#49 の対象は配置後の週次出力にある `KEEP_PRIMARY` 行、生成時刻とジョブの終了値で確認する。 |
| 権限テンプレート・運用ホスト | [#41](https://github.com/maylac/agents-setup/pull/41)、[#46](https://github.com/maylac/agents-setup/pull/46)、[#47](https://github.com/maylac/agents-setup/pull/47) | [運用ホストの確認手順](ops-lane.md)に従い、テンプレートの存在、配置、本人による承認試験を個別に確認する。 |
| 再起動後の復旧 | [#44](https://github.com/maylac/agents-setup/pull/44) | [復旧手順書](recovery-runbook.md)。訓練の実施状況は運用記録で確認する。 |
| フックの同期 | [#51](https://github.com/maylac/agents-setup/pull/51) | `bash tests/audit-sync-fixture.test.sh`、`bash tests/backup-sanitize.test.sh`、配置元での同期監査。 |

Codex の残量に応じた経路と、常時読み込む指示の見直しは別の変更としてレビューする。ホストの識別情報、運用ログ、個別の承認記録は端末側で管理する。
