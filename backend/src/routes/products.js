import { Router } from 'express';
import { db } from '../db.js';
import { HttpError } from '../http.js';
import { parseSearchQuery, rankProducts, searchEnabled } from '../search.js';

const router = Router();

const SORTS = {
  featured: 'featured DESC, review_count DESC',
  'price-asc': 'price_cents ASC',
  'price-desc': 'price_cents DESC',
  rating: 'rating DESC, review_count DESC',
  name: 'name COLLATE NOCASE ASC',
};

export function toProduct(row) {
  return {
    id: row.id,
    slug: row.slug,
    name: row.name,
    brand: row.brand,
    category: row.category,
    type: row.type,
    description: row.description,
    ingredients: row.ingredients,
    size: row.size,
    priceCents: row.price_cents,
    stock: row.stock,
    emoji: row.emoji,
    hue: row.hue,
    rating: row.rating,
    reviewCount: row.review_count,
    featured: Boolean(row.featured),
  };
}

// GET /api/products?category=skin&type=serum&q=vitamin&sort=price-asc&featured=1
router.get('/', async (req, res) => {
  const { category, type, q, sort, featured, search } = req.query;
  const where = [];
  const params = [];

  if (typeof category === 'string' && category) {
    where.push('category = ?');
    params.push(category);
  }
  if (typeof type === 'string' && type) {
    where.push('type = ?');
    params.push(type);
  }
  if (featured === '1') where.push('featured = 1');
  const hasSort = typeof sort === 'string' && Object.hasOwn(SORTS, sort);
  const orderBy = hasSort ? SORTS[sort] : SORTS.featured;
  const select = () => {
    const clause = where.length ? ` WHERE ${where.join(' AND ')}` : '';
    return db.prepare(`SELECT * FROM products${clause} ORDER BY ${orderBy}`).all(...params);
  };

  let text = typeof q === 'string' ? q.trim() : '';
  res.set('X-Bloom-Search', 'classic');
  if (text && searchEnabled && search !== 'classic') {
    const query = parseSearchQuery(text);
    text = query.text;
    if (query.priceCents !== undefined) {
      where.push(query.inclusive ? 'price_cents <= ?' : 'price_cents < ?');
      params.push(query.priceCents);
    }
    const candidates = select();
    const ranked = text && candidates.length ? await rankProducts(text, candidates) : candidates;
    if (ranked) {
      res.set('X-Bloom-Search', 'trained');
      if (!hasSort) return res.json(ranked.map(toProduct));
      const ids = new Set(ranked.map((row) => row.id));
      return res.json(candidates.filter((row) => ids.has(row.id)).map(toProduct));
    }
    res.set('X-Bloom-Search', 'fallback');
  }

  if (text) {
    const like = `%${text.replace(/[%_\\]/g, (c) => `\\${c}`)}%`;
    where.push(`(name LIKE ? ESCAPE '\\' OR brand LIKE ? ESCAPE '\\' OR type LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')`);
    params.push(like, like, like, like);
  }

  res.json(select().map(toProduct));
});

// GET /api/products/meta -> categories and their product types, for building filters
router.get('/meta', (_req, res) => {
  const rows = db.prepare('SELECT category, type, COUNT(*) AS n FROM products GROUP BY category, type ORDER BY category, type').all();
  const categories = {};
  for (const r of rows) (categories[r.category] ||= []).push({ type: r.type, count: r.n });
  res.json({ categories });
});

router.get('/:slug', (req, res) => {
  const row = db.prepare('SELECT * FROM products WHERE slug = ?').get(req.params.slug);
  if (!row) throw new HttpError(404, 'Product not found.');
  const related = db
    .prepare('SELECT * FROM products WHERE category = ? AND id != ? ORDER BY (type = ?) DESC, rating DESC LIMIT 4')
    .all(row.category, row.id, row.type);
  res.json({ ...toProduct(row), related: related.map(toProduct) });
});

export default router;
