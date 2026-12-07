"use client";

/** Provider logos (public/providers, from the MIT-licensed lobehub icon set).
 *  An id without a file falls back to its first letter. */
const LOGOS = new Set(["openai", "anthropic", "openrouter", "nvidia", "google", "mistral", "deepseek", "xai", "together", "fireworks", "cerebras", "perplexity", "cohere", "groq"]);

export function ProviderLogo({ id, label }: { id?: string; label?: string }) {
  return (
    <i aria-hidden className="provider-logo">
      {id && LOGOS.has(id) ? <img src={`/providers/${id}.svg`} alt="" width={18} height={18} /> : (label ?? "?").charAt(0)}
    </i>
  );
}
