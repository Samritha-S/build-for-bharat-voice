import { SarvamAIClient } from "sarvamai";

try {
  process.loadEnvFile();
} catch {
  // .env may not exist if SARVAM_API_KEY is already set in the environment
}

const apiKey = process.env.SARVAM_API_KEY;
if (!apiKey) {
  console.error("Missing SARVAM_API_KEY in .env or environment.");
  process.exit(1);
}

const client = new SarvamAIClient({
  apiSubscriptionKey: apiKey,
});

const response = await client.chat.completions({
  model: "sarvam-105b-conversations",
  messages: [
    { role: "user", content: "Say hello in one short sentence." },
  ],
});

console.log(response.choices[0].message.content);
