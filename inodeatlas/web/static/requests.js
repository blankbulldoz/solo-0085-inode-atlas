export function endpoint(path, query) {
  if (!query) return path;
  const parameters = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (['path', 'scope', 'root'].includes(key) && /[\uD800-\uDFFF]/u.test(value)) {
      parameters.set(`${key}_json`, JSON.stringify(value));
    } else {
      parameters.set(key, value);
    }
  }
  return `${path}?${parameters}`;
}

export async function request(path, { query, json, file, signal } = {}) {
  const body = file ?? (json === undefined ? undefined : JSON.stringify(json));
  const init = body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body,
  };
  if (signal) init.signal = signal;
  const response = await fetch(endpoint(path, query), init);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '无法完成请求');
  return result;
}
