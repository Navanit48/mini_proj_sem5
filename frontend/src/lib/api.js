import axios from 'axios';

const configuredBaseUrl = import.meta.env.VITE_API_BASE_URL;
const localHosts = new Set(['localhost', '127.0.0.1', '::1']);
const pageIsRemote = !localHosts.has(window.location.hostname);
const configuredApiHost = configuredBaseUrl
  ? new URL(configuredBaseUrl, window.location.origin).hostname
  : null;
const API_BASE_URL = pageIsRemote && (!configuredApiHost || localHosts.has(configuredApiHost))
  ? '/api/v1'
  : configuredBaseUrl || 'http://127.0.0.1:8000/api/v1';

const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 90000,
  headers: {
    'Content-Type': 'application/json',
  },
});

let accessToken = null;

export function setAccessToken(value) {
  accessToken = value;
}

// Keep the Supabase bearer token scoped to this API client.
api.interceptors.request.use(
  (config) => {
    const target = new URL(api.getUri(config), window.location.origin);
    if (target.origin !== new URL(API_BASE_URL, window.location.origin).origin) {
      throw new Error('Unexpected API origin');
    }
    if (accessToken) {
      config.headers.Authorization = `Bearer ${accessToken}`;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Response interceptor for handling 401s globally
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const detail = error.response?.data?.detail;
    if (Array.isArray(detail)) {
      error.response.data.detail = detail.map(issue => {
        const field = (issue.loc || []).filter(part => part !== 'body').join('.');
        return [field, issue.msg].filter(Boolean).join(' — ');
      }).join(' ');
    }
    if (error.response?.status === 401 && accessToken && error.config?.headers?.Authorization === `Bearer ${accessToken}` && !error.config.url.startsWith('/auth/')) {
      window.dispatchEvent(new Event('aidflow:unauthorized'));
    }
    return Promise.reject(error);
  }
);

export default api;
