import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { VitePWA } from 'vite-plugin-pwa';
import viteCompression from 'vite-plugin-compression';
import { resolve } from 'path';

// https://vitejs.dev/config/
// Build-Kennung: haengt an den Uebersetzungs-URLs (siehe src/i18n.ts). Ohne sie
// haben die Locale-Dateien ueber alle Builds hinweg dieselbe URL - eine einmal
// falsch oder unvollstaendig gecachte admin.json bleibt dann im Browser haengen
// und laesst JSON.parse scheitern, was den kompletten Namespace ausfallen laesst.
const BUILD_ID = Date.now().toString(36);

export default defineConfig({
  define: {
    __BUILD_ID__: JSON.stringify(BUILD_ID),
  },
  plugins: [
    react(),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['favicon.svg'],
      manifest: {
        name: 'Minabox WebUI',
        short_name: 'Minabox',
        theme_color: '#e65100',
        display: 'standalone',
        background_color: '#ffffff',
        icons: [
          { src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: '/icons/icon-512.png', sizes: '512x512', type: 'image/png' },
          { src: '/icons/icon-maskable-192.png', sizes: '192x192', type: 'image/png', purpose: 'maskable' },
          { src: '/icons/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
        // Puts the box into the phone's share sheet: a link shared from a
        // podcast app or the browser lands on /share, which hands it to the
        // import dialog (see src/pages/ShareTargetPage.tsx). GET rather than
        // POST because a URL is all we take - a POST target would have to be
        // answered by the service worker instead of the SPA router.
        // Only effective once the app is installed to the home screen and
        // served from a trusted origin (HTTPS, or localhost while developing).
        share_target: {
          action: '/share',
          method: 'GET',
          params: { title: 'title', text: 'text', url: 'url' },
        },
        // Long-press on the home screen icon. The manifest is generated at
        // build time and therefore cannot be translated - English, like the
        // app name above.
        shortcuts: [
          {
            name: 'Player',
            short_name: 'Player',
            url: '/player',
            icons: [{ src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png' }],
          },
          {
            name: 'RFID Tags',
            short_name: 'Tags',
            url: '/rfid',
            icons: [{ src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png' }],
          },
        ],
      }
    }),
    // nginx.conf serves these pre-built .gz files directly via gzip_static
    // instead of compressing on every request (see gzip_static docs there).
    viteCompression({
      algorithm: 'gzip',
      ext: '.gz',
    })
  ],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8080',
        changeOrigin: true,
      },
      '/ws': {
        target: 'ws://localhost:8080',
        ws: true,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks: {
          vendor: ['react', 'react-dom', 'react-router-dom'],
          mui: ['@mui/material', '@mui/icons-material'],
        },
      },
    },
  },
});
