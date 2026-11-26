import routes from './response-routes.mjs';
import * as validators from './response-validators.mjs';

// More specific paths must win over a placeholder (e.g. /submissions/by-key).
const patterns = Object.entries(routes).map(([route, definition]) => {
  const [method, path] = route.split(' ');
  const parts = path.split('/');
  return {method, parts, definition, specificity: parts.filter(part => !part.startsWith('{')).length};
}).sort((a, b) => b.specificity - a.specificity);

// The optional health endpoint is versioned separately from the generated local API contract.
function telegramHealth(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const keys = ['schema_version', 'state', 'observed_at', 'pending_update_count', 'last_error_at'];
  const timestamp = x => x === null || typeof x === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?\+00:00$/.test(x) && Number.isFinite(Date.parse(x));
  return Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key)) &&
    value.schema_version === 3 && ['not_configured', 'unknown', 'webhook_not_set', 'queued', 'past_error', 'empty_queue'].includes(value.state) &&
    timestamp(value.observed_at) && timestamp(value.last_error_at) &&
    (value.pending_update_count === null || Number.isInteger(value.pending_update_count) && value.pending_update_count >= 0 && value.pending_update_count <= 2147483647);
}

export function validateResponse(method, path, value, ok = true) {
  if (!ok) return validators.Error(value);
  if (method === 'GET' && path === '/telegram-health') return telegramHealth(value);
  const parts = path.split('?')[0].split('/');
  const match = patterns.find(pattern => pattern.method === method && pattern.parts.length === parts.length &&
    pattern.parts.every((part, i) => part.startsWith('{') ? parts[i].length > 0 : part === parts[i]));
  return !!match && validators[match.definition](value);
}
