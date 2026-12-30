import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_');

  // Vite substitutes public values at build time. Never echo a rejected value.
  for (const [key, value] of Object.entries(env)) {
    if (!value) continue;
    if (/SERVICE_ROLE|SECRET|PASSWORD|PRIVATE_KEY|GROQ_API_KEY|ENCRYPTION_KEY/.test(key)
        || /^(sb_secret_|gsk_)/.test(value.trim())) {
      throw new Error('Server credentials cannot be used in VITE_ settings');
    }
  }
  const anon = env.VITE_SUPABASE_ANON_KEY || '';
  if (anon.split('.').length === 3) {
    let role;
    try {
      role = JSON.parse(Buffer.from(anon.split('.')[1], 'base64url').toString()).role;
    } catch {
      throw new Error('Malformed Supabase public key');
    }
    if (role !== 'anon') throw new Error('Only a public Supabase anon key is allowed');
  }

  return {
    plugins: [
      react(),
      tailwindcss(),
    ],
    resolve: {
      alias: {
        "@": path.resolve(__dirname, "./src"),
      },
    },
    server: {
      proxy: {
        '/api/v1': {
          target: env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000',
          changeOrigin: true,
          configure(proxy) {
            proxy.on('proxyReq', (proxyRequest) => proxyRequest.removeHeader('origin'));
          },
        },
      },
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (!id.includes('node_modules')) return undefined;
            if (/node_modules\/(react|react-dom|scheduler)\//.test(id)) return 'react-vendor';
            if (id.includes('node_modules/@supabase/')) return 'supabase-vendor';
            if (/node_modules\/(framer-motion|motion-dom|motion-utils)\//.test(id)) return 'motion-vendor';
            if (id.includes('node_modules/lucide-react/')) return 'icons-vendor';
            return undefined;
          },
        },
      },
    },
  };
});
