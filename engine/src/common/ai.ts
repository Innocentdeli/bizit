import OpenAI from "openai";
import type { ChatCompletion, ChatCompletionCreateParamsNonStreaming } from 'openai/resources/chat/completions';

/**
 * Text AI for the engine: Google Gemini through its OpenAI-compatible endpoint,
 * the same models Pulse uses. Tries the next model when one is retired, busy or down.
 *
 * Env: GEMINI_API_KEY (required), GEMINI_MODEL, GEMINI_FALLBACK_MODELS (comma-separated).
 */
export const GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/";

const DEFAULT_MODEL = "gemini-3.5-flash-lite";
const DEFAULT_FALLBACKS = "gemini-3.5-flash,gemini-3.1-flash-lite";
const RETRY_STATUSES = new Set([404, 408, 429, 500, 502, 503, 504]);

function apiKey(): string {
  return (process.env.GEMINI_API_KEY || "").trim();
}

export function aiTextConfigured(): boolean {
  return apiKey().length > 0;
}

export function textModels(): string[] {
  const primary = (process.env.GEMINI_MODEL || DEFAULT_MODEL).trim();
  const fallbacks = (process.env.GEMINI_FALLBACK_MODELS ?? DEFAULT_FALLBACKS)
    .split(",")
    .map((m) => m.trim())
    .filter(Boolean);
  return [...new Set([primary, ...fallbacks])];
}

let client: OpenAI | null = null;
function getClient(): OpenAI {
  if (!client) client = new OpenAI({ apiKey: apiKey(), baseURL: GEMINI_OPENAI_BASE_URL, maxRetries: 1 });
  return client;
}

/** A chat completion on the first model that answers. Throws if AI isn't configured or every model fails. */
export async function chatComplete(
  params: Omit<ChatCompletionCreateParamsNonStreaming, "model">,
): Promise<ChatCompletion> {
  if (!aiTextConfigured()) throw new Error("AI text generation is not configured");
  let last: unknown = null;
  for (const model of textModels()) {
    try {
      return await getClient().chat.completions.create({ ...params, model });
    } catch (err) {
      last = err;
      const status = (err as { status?: number }).status;
      if (status !== undefined && !RETRY_STATUSES.has(status)) throw err;
    }
  }
  throw last;
}

/** The text of the first choice, or "" if there was none. */
export async function completeText(params: Omit<ChatCompletionCreateParamsNonStreaming, "model">): Promise<string> {
  const res = await chatComplete(params);
  return res.choices[0]?.message?.content?.trim() ?? "";
}
