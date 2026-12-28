import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const PROD_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' http://127.0.0.1:* data: blob:; font-src 'self' data:; connect-src 'self' http://127.0.0.1:*; frame-src 'self' http://127.0.0.1:* blob:; object-src 'none'; base-uri 'self';";

const cspBuildPlugin = {
  name: 'stratum-prod-csp',
  apply: 'build' as const,
  transformIndexHtml(html: string) {
    return html.replace(
      '<meta name="viewport"',
      `<meta http-equiv="Content-Security-Policy" content="${PROD_CSP}" />\n    <meta name="viewport"`
    );
  },
};

export default defineConfig({
  base: './',
  plugins: [react(), cspBuildPlugin],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1800,
    rollupOptions: {
      output: {
        manualChunks(id: string) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('/three/') || id.includes('\\three\\')) return 'three';
          if (id.includes('@codemirror') || id.includes('@lezer')) return 'codemirror';
          if (
            id.includes('react-markdown') ||
            id.includes('remark-') ||
            id.includes('rehype-') ||
            id.includes('/katex/') ||
            id.includes('\\katex\\')
          ) {
            return 'markdown';
          }
          if (
            id.includes('/react/') ||
            id.includes('\\react\\') ||
            id.includes('/react-dom/') ||
            id.includes('\\react-dom\\') ||
            id.includes('lucide-react')
          ) {
            return 'vendor';
          }
          return undefined;
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    exclude: ['**/node_modules/**', '**/dist/**', '**/e2e/**'],
  },
} as never);
