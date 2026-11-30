import { createHash, randomUUID } from 'node:crypto';
import { mkdir, readdir, readFile, rename, rm, writeFile } from 'node:fs/promises';
import sharp from 'sharp';

const originals = new URL('../public/images/products/', import.meta.url);
const output = new URL('../public/images/responsive-products/', import.meta.url);
const generated = new URL('../src/generated/', import.meta.url);
const widths = [96, 192, 384, 640, 800];
const outputFiles = new Set();
const candidatesByPhoto = new Map();
const products = new Map();

function digest(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}

async function writeAtomically(destination, bytes) {
  const temporary = new URL(`.${randomUUID()}.tmp`, destination);
  try {
    await writeFile(temporary, bytes);
    await rename(temporary, destination);
  } finally {
    await rm(temporary, { force: true });
  }
}

async function encodeCandidates(original, photoKey, existingFiles) {
  const { width, height } = await sharp(original).metadata();
  const fullWidth = Math.min(width, height, widths.at(-1));
  const sizes = [...widths.filter(size => size < fullWidth), fullWidth];
  const candidates = await Promise.all(sizes.map(async size => {
    const file = `${photoKey}-${size}.webp`;
    if (!existingFiles.has(file)) {
      const bytes = await sharp(original).autoOrient()
        .resize(size, size, { fit: 'cover' })
        .webp({ quality: 81, effort: 4 })
        .toBuffer();
      await writeAtomically(new URL(file, output), bytes);
    }
    outputFiles.add(file);
    return `/images/responsive-products/${file} ${size}w`;
  }));
  return candidates.join(', ');
}

await Promise.all([mkdir(output, { recursive: true }), mkdir(generated, { recursive: true })]);
const existingFiles = new Set(await readdir(output));
const encoder = digest(Buffer.concat([
  await readFile(new URL(import.meta.url)),
  Buffer.from(JSON.stringify(sharp.versions)),
]));

for (const file of (await readdir(originals)).sort()) {
  if (!/^[a-z0-9-]+\.jpg$/.test(file)) continue;
  const original = await readFile(new URL(file, originals));
  const checksum = digest(original);
  if (!candidatesByPhoto.has(checksum)) {
    const photoKey = digest(`${encoder}:${checksum}`).slice(0, 20);
    candidatesByPhoto.set(checksum, await encodeCandidates(original, photoKey, existingFiles));
  }
  products.set(file.slice(0, -4), candidatesByPhoto.get(checksum));
}

await writeAtomically(new URL('product-images.json', generated), JSON.stringify(Object.fromEntries(products), null, 2) + '\n');

for (const file of existingFiles) {
  if (/^[a-f0-9]{20}-[0-9]+\.webp$/.test(file) && !outputFiles.has(file)) {
    await rm(new URL(file, output), { force: true });
  }
}

console.log(`Prepared ${outputFiles.size} WebP files for ${products.size} products.`);
