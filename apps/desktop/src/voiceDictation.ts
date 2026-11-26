const PUNCTUATION_RULES: [RegExp, string][] = [
  [/\s*\bponto de interroga[çc][ãa]o\b\s*/gi, "? "],
  [/\s*\bponto de exclama[çc][ãa]o\b\s*/gi, "! "],
  [/\s*\bponto e v[íi]rgula\b\s*/gi, "; "],
  [/\s*\bdois pontos\b\s*/gi, ": "],
  [/\s*\bponto final\b\s*/gi, ". "],
  [/\s*\bv[íi]rgula\b\s*/gi, ", "],
  [/\s*\bnovo par[áa]grafo\b\s*/gi, "\n\n"],
  [/\s*\b(?:nova linha|pr[óo]xima linha)\b\s*/gi, "\n"],
];

export function formatDictationText(raw: string, spokenPunctuation: boolean): string {
  const normalized = raw.replace(/\r\n?/g, "\n").trim();
  if (!normalized) return "";
  if (normalized.length > 10_000) {
    throw new Error("Trecho ditado excede 10.000 caracteres.");
  }
  if (!spokenPunctuation) {
    return normalized.replace(/[^\S\n]+/g, " ");
  }
  let formatted = normalized.replace(/[^\S\n]+/g, " ");
  for (const [pattern, replacement] of PUNCTUATION_RULES) {
    formatted = formatted.replace(pattern, replacement);
  }
  formatted = formatted
    .replace(/ +([.,!?;:])/g, "$1")
    .replace(/([.,!?;:])([^\s\n])/g, "$1 $2")
    .replace(/ *\n */g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  formatted = formatted.replace(/(^|[.!?]\s+|\n)([a-zà-ú])/g, (_, prefix: string, letter: string) => `${prefix}${letter.toUpperCase()}`);
  if (formatted.length > 10_000) {
    throw new Error("Trecho ditado excede 10.000 caracteres.");
  }
  return formatted;
}

export function appendDictationDraft(current: string, addition: string, maxLength: number = 10_000): string {
  const cleanAddition = addition.trim();
  if (!cleanAddition) return current;
  if (!current.trim()) {
    if (cleanAddition.length > maxLength) {
      throw new Error(`Texto excede o limite de ${maxLength} caracteres.`);
    }
    return cleanAddition;
  }
  const separator = current.endsWith("\n") ? "" : " ";
  const combined = `${current.trimEnd()}${separator}${cleanAddition}`;
  if (combined.length > maxLength) {
    throw new Error(`Adicionar este trecho excede o limite de ${maxLength} caracteres; reduza ou salve em partes.`);
  }
  return combined;
}
