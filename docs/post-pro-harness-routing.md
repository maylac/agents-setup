# Claude と Codex の使い分け

通常の実装・調査・レビューは Claude Code が担当する。対話セッションで切り出す独立した小作業は Antigravity と Grok Build を先に使う。Codex を選ぶのは、Claude の代替、独立レビュー、または Codex の明示指定がある場合。アカウントのプラン名や CLI のログイン状態から残量を推定しない。共通の判断基準は [home/AGENTS.md](../home/AGENTS.md) にある。

## 起動前に確認すること

Mac 側で実際に使う Codex CLI の app-server に `account/rateLimits/read` を要求する。対象のアカウントの現在値を使い、Codex の集計枠と適用される Codex 個別枠を確認する。各枠の primary / secondary など、適用されるすべての期間で残量が **10% を超える**ことが条件。使用率で返る場合は `100 - usedPercent` が残量になる。無関係な製品の利用枠は含めない。

| 状況 | 運用 |
| --- | --- |
| 全対象枠の残量が 10% 超 | 必要な Codex 作業を開始できる。次の起動前に再確認する |
| 一つでも 10% 以下、必要な枠が読めない、古い値しかない | Codex を見送る。許可済みの次の候補があれば使う |
| Codex またはそのレビュアーが固定されている | 残量不足・不明なら理由を記録して待つ |
| 独立レビューが必須 | 契約に合う別の担当に依頼する。別 harness の指定がある場合はそれも満たす。該当者がいなければレビュー待ちとする |

残量プローブを含む版の bridge が導入済みなら、次の読み取り確認を使える。照会するのは、実際に作業を起動する CLI・認証プロファイル（`CODEX_HOME`）・モデルと同じ組み合わせに限る。bridge 用と対話用で実行ファイルやプロファイルが異なり得るため、一方の結果で他方の可否を決めない。通常の終了コードは 0 が利用可、1 が見送り。コマンドやプローブが利用できない場合も残量不明として扱う。

bridge の配車では、bridge と同じ実行環境（`BRIDGE_CODEX_BIN` と `CODEX_HOME`）で確認する。例の gpt-6-luna は契約で使うモデル名に置き換える。

```sh
cd slack-bridge
python3 - gpt-6-luna <<'PY'
import os
import sys

import harness

reason = harness.codex_quota_block(os.environ.get("BRIDGE_CODEX_BIN", "codex"), model=sys.argv[1])
print(reason or "Codex quota available")
sys.exit(int(reason is not None))
PY
```

対話セッションで `skills/cross-harness-collab/scripts/consult.py --target codex` を起動する前は、helper と同じシェル環境（同じ `CODEX_HOME`）で、helper と同じく PATH 上の `codex` を symlink 解決した実行ファイルを照会する。`BRIDGE_CODEX_BIN` は使わない。モデルは helper に渡すものと合わせる（既定は `--mode consult` が gpt-6-astra、`--mode work` が gpt-6-luna、`--model` 指定時はその値）。

```sh
cd slack-bridge
python3 - gpt-6-astra <<'PY'
import shutil
import sys
from pathlib import Path

import harness

cli = shutil.which("codex")
reason = harness.codex_quota_block(str(Path(cli).resolve()), model=sys.argv[1]) if cli else "codex CLI is not installed"
print(reason or "Codex quota available")
sys.exit(int(reason is not None))
PY
```

Bridge 契約の `agent: codex` 単独は最初の候補を選ぶ。残量が足りなければ許可済みの次候補へ進む。`model:` 単独と `fallback: off` は固定で、利用不可なら blocked。`model:` と `fallback: allow` の併記では次候補も使える。

運用中の bridge への反映は別作業。導入状態が不明な場合は、Codex を含む可能性のある自動 fallback を起動しない。通常の作業は Claude に固定して進める。別 harness のレビューが必要なら、許可された読み取り専用の候補を使う。

## 指示の所在と適用範囲

| 対象 | 残量との関係 |
| --- | --- |
| `home/AGENTS.md`、`home/CLAUDE.md`、`codex/AGENTS.md` | 前者が共通の正本。後二つはそこへの symlink。リポジトリ直下の `AGENTS.md` とその `CLAUDE.md` alias、`claude/AGENTS.md` はリポジトリの作業案内 |
| `home/claude-header.md`、`home/soul-core.md` | Claude と Hermes の入力。生成先はそれぞれ `claude/CLAUDE.md` と `~/.hermes/SOUL.md`。Hermes も Claude を第一選択にする |
| `skills/cross-harness-collab`、`skills/autonomous-team` | Codex を呼ぶ前に caller が共通条件を確認する。残量があっても、通常の分割作業は共通指示の Default split に従い Antigravity と Grok Build を先に使う。独立レビューのスナップショット要件は継続する |
| `docs/grok-bot/dispatcher-instructions.md`、`skills/phone-dispatcher/SKILL.md`、`docs/grok-bot/bot-roles.md` | Dispatcher 指示書とスキル本文は同一。起票時の契約、次の許可済み候補、異なる harness によるレビューの条件を記す |
| `slack-bridge/routing.json`、`slack-bridge/harness.py` | 候補の順序と実行時判定。候補に Codex があるだけでは起動条件を満たさない。`agent: cursor` は読み取り専用の単独経路 |
| `templates/codex-config.public.toml`、`codex/agents/*.toml` | Astra/Luna と effort は、Codex を選んだ後の役割設定。`templates/codex-config.workspace-write.toml` は権限テンプレート。モデル、sandbox、approval の値は維持する |
| `skills/exam-rule-shorts`、`skills/hatch-pet`、`skills/udemy-mockexam-exporter` | それぞれ Codex 専用の連続ジョブ、画像生成ワーカー、Luna 翻訳がある。各起動で確認できない専用工程は保留する。動画の独立監査や翻訳後のデータ確認も引き続き必要 |
| `skills/udemy-learning-pipeline`、`skills/orchestration`、`skills/agmsg` | 学習資産の通常作成は Claude。Orca の明示モデルによる引き継ぎ、agmsg の明示的な Codex 起動にも共通条件が適用される |
| `claude/agents/fable-advisor.md`、`claude/agents/fable-verifier.md` | 通常の計画・レビューの担当は Claude。明示依頼で使う Fable エージェントはモデル固定を保つ |
| `skills/quota-burndown`、`skills/fable-escalation`、`evals/model-selection` | 順に、利用者が期間・終了条件を決めた枠消化、明示指定の Claude Fable、指定 Claude モデルの比較実験。通常の Codex 使用を始める根拠にはしない |
| `skills/vantik-weakness-shorts` | 配信手順で Codex が任意の引き継ぎ先として挙がる。利用時は残量条件、既存の権限境界、対象の本番操作の承認を確認する |
| 日付入りの harness 監査・learnings・計画、`docs/grok-bot/activation-plan.md` の実施記録、`ops-hub-header.md` の過去の手動 Issue | 過去の実行モデルや選定理由の記録。現在の配車には共通指示と実行時の残量を使う |

確認用の symlink を張った一時 HOME で `scripts/sync-instructions.sh` を実行した後、同じ環境で `--check` を実行すれば Claude と Hermes の生成結果を検証できる。Dispatcher の本文一致は `python3 tests/test_phone_dispatcher_skill_parity.py` で確認できる。
