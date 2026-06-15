# translate_bot

Discord ボイスチャンネルの会話を **リアルタイム翻訳** して、テキストチャンネルに投稿する Bot。
League of Legends のスクリム（練習試合）における日韓・日英など多言語チームの円滑な意思疎通を目的に開発。

## 🎯 主な機能

- 🎙️ Discord ボイスチャンネルから音声を取得
- 🧠 **Whisper v3 Turbo**（ローカル GPU 推論、faster-whisper）で文字起こし
- 🌐 **OpenAI gpt-4o-mini** で 日本語 ↔ 韓国語 翻訳
- 💬 Discord テキストチャンネルに「元発言＋翻訳」を投稿
- 📝 全発言を `transcript_YYYY-MM-DD.txt` にタイムスタンプ付きで保存
- 🏷️ Discord ロールに応じた話者言語の自動判定
- 📖 LoL 専門用語のプロンプト注入 + カスタム固有名詞登録 (`!term_add`)
- 🪄 直近10発言のコンテキスト保持による翻訳の一貫性
- 🛡️ DAVE E2EE 対応（discord-ext-voice-recv 0.5.3a のバグを Monkey Patch で回避）

## 🏗️ システム構成

```
[Discord Voice Channel] ──Opus──> [main.py + voice_recv]
                                      │
                                      ▼
                            [audio_processing.py]
                              ├─ AudioBuffer (per-user)
                              └─ TranscribingSink
                                  │ PCM 48kHz stereo → 16kHz mono float32
                                  ▼
                            [faster-whisper.transcribe()]
                              language: ja or ko (forced from Discord role)
                              initial_prompt: LoL terminology
                              vad_filter: True
                                  │
                                  ▼ text
                            [translator.py]
                              ├─ system prompt with target language + context
                              └─ OpenAI Chat Completions API
                                  │
                                  ▼ translated text
                            [main.py callback]
                              ├─ Discord ctx.send(formatted message)
                              └─ Append to transcript_YYYY-MM-DD.txt
```

## 📦 必要環境

- **Python 3.10+**
- **NVIDIA GPU** (CUDA対応、推奨 RTX 2080 以上 / VRAM 8GB+)
  - CPU でも動くが大幅に遅くなる
- **opus** ライブラリ（音声デコード用）
  - Windows: `opus.dll` をプロジェクトルートに配置
  - macOS: `brew install opus`
  - Linux: `apt install libopus0` 等

## 🚀 起動方法

```bash
# 1. 依存をインストール
pip install -r requirements.txt

# 2. 環境変数を設定
cp .env.example .env
# .env を編集して DISCORD_TOKEN と OPENAI_API_KEY を入れる

# 3. Discord ロール ↔ 言語マッピングを設定
cp roles.example.json roles.json
# (※ roles.json は別途用意が必要)

# 4. 起動
python main.py

# 5. Discord 上でボイスチャンネルに参加してから
!join
```

## ⚙️ Discord コマンド

| コマンド | 用途 |
|---|---|
| `!join` | Bot を自分のいるボイスチャンネルに参加させる |
| `!leave` | Bot をボイスチャンネルから退出させる |
| `!term_add <name> [translation]` | カスタム固有名詞を登録 |
| `!term_remove <name>` | カスタム固有名詞を削除 |
| `!term_list` | 登録済みの固有名詞を一覧表示 |

## 🔧 設定 (`config.py`)

主な設定項目:

| 設定 | デフォルト | 説明 |
|---|---|---|
| `OPENAI_MODEL` | `gpt-4o-mini` | 翻訳に使う OpenAI モデル |
| `WHISPER_MODEL_SIZE` | `deepdml/faster-whisper-large-v3-turbo-ct2` | Whisper モデル |
| `WHISPER_DEVICE` | `cuda` | 推論デバイス |
| `WHISPER_COMPUTE_TYPE` | `int8_float16` | 量子化型 |
| `WHISPER_BEAM_SIZE` | `1` | ビームサーチ幅 |
| `SILENCE_THRESHOLD` | `0.5` 秒 | 発話区切り判定の無音時間 |
| `MIN_DURATION` | `1.0` 秒 | 翻訳対象とする最低発話時間 |
| `CONTEXT_MAX_SIZE` | `10` | 翻訳時に渡す直近発話数 |
| `LOL_TERMS` | (LoL専門用語) | Whisper プロンプトに注入する用語集 |

## 📁 ファイル構成

```
translate_bot/
├── main.py                  # Discord Bot エントリーポイント
├── translator.py            # OpenAI 翻訳ラッパー
├── audio_processing.py      # 音声バッファ + Whisper 呼び出し
├── config.py                # 環境変数 / モデル設定 / LoL 用語辞書
├── term_manager.py          # カスタム固有名詞管理 (※公開前リポジトリには未含)
├── context_manager.py       # 翻訳コンテキスト管理 (※公開前リポジトリには未含)
├── roles.json               # Discord ロール↔言語マッピング (gitignore)
├── .env                     # 認証情報 (gitignore)
├── opus.dll / libopus.*     # 音声デコードライブラリ (gitignore)
├── requirements.txt
├── .env.example
└── README.md
```

## 🔒 セキュリティ

- `.env` / `roles.json` / `transcript_*.txt` / `bot_debug.log` は `.gitignore` で除外
- Discord Bot Token と OpenAI API Key は **環境変数のみで管理**
- 認証情報がコード内にハードコードされていないか自動チェック対象

## 📝 ノート

このリポジトリは **本番稼働中の Windows 機の `C:\translate-azure3\` から取得したスナップショット** です。
以下のファイルは本リポジトリには含まれていません（本番機側にのみ存在）:

- `term_manager.py` / `context_manager.py` — main.py が import している補助モジュール
- `roles.json` — Discord ロールIDと言語の対応
- 各種 `test_*.py` — 開発用テストスクリプト
- `populate_terms.py` / `verify_config.py` — メンテナンススクリプト

本番機が復旧次第、追加コミットで補完予定。

## 📜 ライセンス

Internal use — New Meta Inc.
