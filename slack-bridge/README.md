# slack-bridge

Mac mini 上で GitHub Issue の契約を受け取り、許可されたリポジトリの作業用 worktree でエージェントを実行する bridge です。GitHub transport では、既存の `gh` ログインを使います。Slack transport もサポートします。設定、認証、launchd の変更は運用者が明示的に行います。

## 診断

```sh
python3 slack-bridge/doctor.py
python3 slack-bridge/doctor.py --check-github
```

診断は既定で `$HOME/.config/slack-bridge/env` をデータとして読み、必須キーの有無、許可パス、CLI、macOS launchd の状態を JSON で報告します。env ファイルを shell として読み込まず、値や認証情報も表示しません。`--check-github` は `gh repo view` の読み取り確認を追加します。`present` は存在確認の結果であり、Grok Bot の connector や本物の Issue handoff が動く証明ではありません。エンドツーエンドは常に `unknown` と表示します。

## 契約

Grok Build (`agent: grok`) と Antigravity (`agent: agy`) も同じ契約、共有 `~/AGENTS.md`、`~/.agents/skills` を使います。Grok Build は `BRIDGE_GROK_ENABLED=1` で有効化し、Antigravity の既定モデルは `gemini-helium-low` です。インストール済みの両CLIのグローバル指示書は `scripts/install.sh --apply-instructions` で共有正本へ接続し、`scripts/sync-instructions.sh --check` で確認できます。

ヘッダーと本文の間に空行を一つ入れます。ヘッダー行に説明コメントを書かないでください。

```text
agent: claude
repo: $HOME/workspace/<repo>
model: claude-opus-5-5

Goal: 1〜2文
Owned files: 変更を許可するパス
Acceptance:
  - 実行可能な確認コマンドと期待結果
Time budget: 30m
```

通常の実装は `agent: claude` で依頼します。既定の Claude 経路は Opus、Sonnet の順です。モデルを明示した例のような契約は、そのモデルに固定されます。別経路への移行も許すときは `fallback: allow` を明示します。issue の結果コメントには、経路名、skip 理由、unavailable の種別、CLI の文言から抜き出した解除時刻（時刻とタイムゾーン名だけ）、bridge の再試行時刻だけを載せます。CLI の生エラー行と失敗時の stderr は、bridge のローカルログ（stderr）とクールダウンファイルにだけ残します。blocked のときは CLI の出力末尾を載せず、failed のときは stdout の末尾だけを載せます。

bridge は Codex の起動直前に、設定された Codex CLI の `account/rateLimits/read` を照会します。有効な枠すべてで残量が 10% を超えるときに実行し、10% 以下、上限到達、計測不能のときは理由を記録して次の許可済み経路に進みます。10% は次の作業用に残す運用上の余裕です。明示的に Codex に固定した契約では、条件を満たさなければ `blocked` で返ります。Cursor は専用の読み取り経路です。

パス内の `<user>` は Mac mini の実際のユーザー名に置き換えます。`cursor` は本統合に必要な読み取り専用レビュー route です。実 CLI と認証を確認するまでは無効のままにし、確認後に有効化します。Cursor に実装や修正を委任しません。bridge は Cursor CLI の help が読み取り専用の `--mode ask` を示さない場合も拒否します。対話セッションからの利用と Issue 契約は [Cursor チーム連携](../docs/cursor-team.md) を参照してください。設定例は [Grok Bot 導入ガイド](../docs/grok-bot/README.md) を参照してください。

## 動作と結果確認

bridge の `done` は agent process が終了コード 0 と空でない結果報告を返したことを示します。Dispatcher はそれだけで利用者向けの完了とせず、報告された PR の head、CI/check 結果、成果物の存在と内容を確認し、必要なら agent-task を再開する前に追加の証拠を求めます。

設定されていない接続先は未接続として扱います。`doctor.py` は設定の存在を診断しますが、Issue の作成、daemon の起動、エージェントの推論は行いません。

GitHub transport の追加設定は任意です。`BRIDGE_APPROVAL_ASSIGNEE` は `needs-approval` 時に通知対象として assignee を追加します。`BRIDGE_APPROVERS` は承認再開を許可する GitHub login のカンマ区切りリストです。空の場合は再開しません。bridge が GitHub API に使う login は `gh api user --jq .login` で判定します。本人のスマホ login を承認者にし、bridge 用の bot identity は `GH_TOKEN` で分ける運用を推奨します。設定値や token は診断出力に表示しません。

`BRIDGE_SCOPE_FILE` は既定で `$HOME/.local/state/slack-bridge/scopes.json` です。agent を実行して閉じた契約の Owned files は 24 時間重複確認に使われます。承認待ちコメントには bridge が worktree path と branch を記録し、承認再開ではその既存 worktree を検証して再利用します。任意の `source:` 行は `https://github.com/owner/repo/issues/123#issuecomment-456 sha256:<64桁の小文字hex>` 形式で指定します。bridge は GitHub API から本文を取り、UTF-8 byte列のハッシュ一致後にだけ原文を agent へ渡します。

`BRIDGE_GH_TIMEOUT_SECONDS` は `gh` の各呼び出しの上限秒数です（既定値: `60`）。タイムアウトするとその poll は失敗し、bridge は次の poll で再試行します。GitHub poll が正常に終わると `BRIDGE_HEARTBEAT_FILE`（既定値: `$HOME/.local/state/slack-bridge/last_poll`）へ epoch 秒を原子的に記録します。`doctor.py` は最終 poll が 300 秒より古い場合に警告します。完了したタスクの clean な worktree は削除しますが branch は残します。dirty な worktree と `needs-approval` の worktree は保持し、結果コメントにパスを記録します。
