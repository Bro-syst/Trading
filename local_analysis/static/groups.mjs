/* Product group suggestion from the words of ТОВАРНЫЕ-ГРУППЫ.md («Слова для автоподбора»).
 * Each entry is the beginning of a word; several words form a phrase of consecutive words.
 * A match is a suggestion only: the operator confirms groups by saving the form. */

const WORD = /[0-9a-zа-яё]+(?:-[0-9a-zа-яё]+)*/giu;
const fold = value => value.toLowerCase().replaceAll('ё', 'е');

// Words of a text with their positions, so the original wording can be quoted back.
function words(text) {
  const result = [];
  for (const match of String(text ?? '').matchAll(WORD)) result.push({word: fold(match[0]), start: match.index, end: match.index + match[0].length});
  return result;
}

// {group: [quoted fragments]} in dictionary order; a group appears once, each fragment once.
export function matchGroups(text, keywords) {
  const source = String(text ?? '');
  const tokens = words(source);
  const found = new Map();
  for (const [group, entries] of Object.entries(keywords || {})) {
    for (const entry of entries || []) {
      const parts = fold(entry).split(/\s+/).filter(Boolean);
      if (!parts.length) continue;
      for (let i = 0; i + parts.length <= tokens.length; i += 1) {
        if (!parts.every((part, k) => tokens[i + k].word.startsWith(part))) continue;
        const fragment = source.slice(tokens[i].start, tokens[i + parts.length - 1].end);
        if (!found.has(group)) found.set(group, []);
        const list = found.get(group);
        if (!list.some(item => fold(item) === fold(fragment))) list.push(fragment);
      }
    }
  }
  return Object.fromEntries(found);
}

// Groups for a position: words of the purpose and subject first, then (when given) the message texts;
// the model's terms.groups candidates are added. Only names of the dictionary are returned.
export function suggestGroups({purpose = [], messages = [], claims = [], groups = [], keywords = {}}) {
  const known = new Set(groups);
  const byWords = matchGroups(purpose.filter(Boolean).join('\n'), keywords);
  const fromWords = Object.keys(byWords).length ? byWords : matchGroups(messages.filter(Boolean).join('\n'), keywords);
  const result = new Map();
  for (const [group, fragments] of Object.entries(fromWords)) if (known.has(group)) result.set(group, {group, words: fragments, model: null});
  for (const claim of claims) {
    if (claim?.name !== 'terms.groups' || !known.has(claim.value)) continue;
    const item = result.get(claim.value) || {group: claim.value, words: [], model: null};
    item.model = claim.excerpt || claim.value;
    result.set(claim.value, item);
  }
  // The dictionary order, so the chips and the note read the same way as the list.
  return groups.filter(name => result.has(name)).map(name => result.get(name));
}
