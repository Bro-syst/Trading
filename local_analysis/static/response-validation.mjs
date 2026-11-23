import routes from './response-routes.mjs';
import * as validators from './response-validators.mjs';

// More specific paths must win over a placeholder (e.g. /submissions/by-key).
const patterns = Object.entries(routes).map(([route, definition]) => {
  const [method, path] = route.split(' ');
  const parts = path.split('/');
  return {method, parts, definition, specificity: parts.filter(part => !part.startsWith('{')).length};
}).sort((a, b) => b.specificity - a.specificity);

export function validateResponse(method, path, value, ok = true) {
  if (!ok) return validators.Error(value);
  const parts = path.split('?')[0].split('/');
  const match = patterns.find(pattern => pattern.method === method && pattern.parts.length === parts.length &&
    pattern.parts.every((part, i) => part.startsWith('{') ? parts[i].length > 0 : part === parts[i]));
  return !!match && validators[match.definition](value);
}
