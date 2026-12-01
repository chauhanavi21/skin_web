const SEARCH_URL = process.env.BLOOM_SEARCH_URL;

export const searchEnabled = Boolean(SEARCH_URL);

const PRICE_LIMIT = /(?:^|\s)(under|below|less than|up to|at most)\s*\$\s*(\d{1,7})(?:\.(\d{1,2}))?(?=$|\s)/i;

export function parseSearchQuery(query) {
  const match = query.match(PRICE_LIMIT);
  if (!match) return { text: query };
  const [phrase, operator, dollars, cents = ''] = match;
  const priceCents = Number(dollars) * 100 + Number(cents.padEnd(2, '0'));
  const inclusive = ['up to', 'at most'].includes(operator.toLowerCase());
  return { text: query.replace(phrase, ' ').trim(), priceCents, inclusive };
}

export async function rankProducts(query, rows) {
  if (query.length > 512) return null;
  try {
    const response = await fetch(new URL('/rank', SEARCH_URL), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        query,
        products: rows.map(({ id, name, brand, type, description, ingredients }) => (
          { id, name, brand, type, description, ingredients }
        )),
      }),
      signal: AbortSignal.timeout(1500),
    });
    if (!response.ok) return null;
    const { ids } = await response.json();
    const byId = new Map(rows.map((row) => [row.id, row]));
    if (!Array.isArray(ids) || new Set(ids).size !== ids.length || ids.some((id) => !byId.has(id))) return null;
    return ids.map((id) => byId.get(id));
  } catch {
    return null;
  }
}
