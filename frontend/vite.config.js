import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The dev server proxies /api to the backend. Set API_URL if the backend isn't on port 4000
// (for example when another project already uses that port).
const API_URL = process.env.API_URL || 'http://localhost:4000';

const productImageCache = {
  name: 'bloom-product-image-cache',
  configurePreviewServer({ config, middlewares }) {
    const dist = resolve(config.root, config.build.outDir);
    middlewares.use((req, res, next) => {
      const path = req.url?.split('?', 1)[0];
      if (/^\/images\/responsive-products\/[a-f0-9]{20}-[0-9]+\.webp$/.test(path) && existsSync(resolve(dist, '.' + path))) {
        res.setHeader('Cache-Control', 'public, max-age=31536000, immutable');
      }
      next();
    });
  },
};

export default defineConfig({
  plugins: [react(), productImageCache],
  server: {
    port: 5173,
    proxy: { '/api': API_URL },
  },
});
