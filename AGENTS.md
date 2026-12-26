# Switchboard handoff

Read [NEW-PC.md](NEW-PC.md) first. This is the full call centre and dashboard.
The owner selected **Cohere Transcribe 2 Nano** for English recognition on the Intel Core
i9-14900K, **Huihui Qwen3.5 2B Abliterated Q4_K_M** for the brain and **Drama 3 P95**
for speech on the RTX 3090 24 GB. Keep these choices for the new PC.

- Use `Setup 3090.cmd`, `Talk 3090.cmd` and `Start Switchboard 3090.cmd`. The other
  launchers and older README measurements concern the previous installation.
- The 3090 integration awaits testing on the destination PC. The owner requested no
  more local tests or model downloads on the 3080. On the 3090, start with one
  microphone conversation. Check for voice fallback before testing concurrency.
- Never commit local secrets, lead lists, databases, call recordings, logs or the runtime.
  Keep the existing AI disclosure and do-not-call handling. Never place live calls
  as part of setup or testing.
- The owner uses an LG Magic Remote through CouchLink and microphone dictation.
  Prefer visible plain-text questions over collapsed cards. If a required tool asks
  a question, also show it and its choices in chat when permitted.
