// HF etiketinin türü; GGUF Hub kartındaki ikon ve ipucu buna göre seçilir. Sıra önemli.
const oneOf = (...words) => new RegExp(`^(${words.join('|')})$`);

const RULES = [
  ['base', /^base_model:/],
  ['license', /^license:/],
  ['dataset', /^dataset:/],
  ['paper', /^(arxiv|doi):/],
  ['region', /^region:/],
  ['format', oneOf('gguf', 'safetensors', 'onnx', 'mlx', 'pytorch', 'openvino', 'exl2')],
  ['engine', /^(llama\.cpp|llama-cpp|transformers|diffusers|sentence-transformers|ollama|vllm|lmstudio|peft)$|\.cpp$/],
  ['uncensored', oneOf('abliterated', 'uncensored', 'heretic', 'decensored', 'nsfw')],
  ['quant', /^(quantized|imatrix|quantization|4bit|8bit)$|^i?q\d/],
  ['reasoning', /reasoning|thinking|reasoner/],
  ['code', /^(code|coder|coding)$|code-/],
  ['tools', oneOf('tool-use', 'tools', 'function-calling', 'agent', 'agents', 'mcp')],
  ['vision', /image|vision|video|multimodal/],
  ['audio', /speech|audio|tts|asr|voice/],
  ['embedding', /embedding|feature-extraction|sentence-similarity|rerank/],
  ['chat', oneOf('text-generation', 'conversational', 'chat', 'text2text-generation', 'question-answering', 'summarization', 'translation')],
  ['compat', oneOf('endpoints_compatible', 'text-generation-inference', 'autotrain_compatible')],
  ['language', /^(multilingual|[a-z]{2})$/],
];

export function tagKind(tag) {
  const s = tag.toLowerCase();
  return RULES.find(([, re]) => re.test(s))?.[0] ?? 'other';
}
