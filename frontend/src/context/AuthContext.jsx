import { createContext, useContext, useState, useEffect } from 'react';
import { supabase } from '../lib/supabase';
import api, { setAccessToken } from '../lib/api';

const AuthContext = createContext();

// Demo mode: enabled when Supabase credentials are placeholders
const DEMO_MODE = import.meta.env.VITE_SUPABASE_URL?.includes('placeholder') ||
                  import.meta.env.VITE_SUPABASE_URL?.includes('your-project-ref') ||
                  !import.meta.env.VITE_SUPABASE_URL;

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    // If demo mode, check for a persisted demo session
    if (DEMO_MODE) {
      localStorage.removeItem('aidflow_demo_session');
      setLoading(false);
      return;
    }

    let revision = 0;
    const applySession = async (activeSession) => {
      const request = ++revision;
      setSession(activeSession);
      if (!activeSession) {
        setUser(null);
        setAccessToken(null);
        setLoading(false);
        return;
      }

      setUser(current => current?.id === activeSession.user.id ? current : null);
      setAccessToken(activeSession.access_token);
      try {
        const { data } = await api.get('/auth/me');
        if (request !== revision) return;
        setUser({ ...activeSession.user, profile: data.profile, role: data.role });
      } catch (error) {
        if (request !== revision) return;
        setUser(error.response?.status === 401 ? null : { ...activeSession.user, profile: null });
      } finally {
        if (request === revision) setLoading(false);
      }
    };

    // INITIAL_SESSION is delivered by the auth subscription.

    // Listen for changes on auth state
    const { data: { subscription } } = supabase.auth.onAuthStateChange((_event, session) => {
      applySession(session);
    });

    // Listen for Axios 401s
    const handleUnauthorized = async () => {
      // Attempt to refresh or logout
      const { data, error } = await supabase.auth.refreshSession();
      if ((!error && !data.session) || [400, 401, 403].includes(error?.status)) {
        await supabase.auth.signOut({ scope: 'local' });
      }
    };
    
    window.addEventListener('aidflow:unauthorized', handleUnauthorized);

    return () => {
      revision++;
      subscription.unsubscribe();
      window.removeEventListener('aidflow:unauthorized', handleUnauthorized);
    };
  }, []);

  const login = async (email, password) => {
    if (DEMO_MODE) {
      throw new Error('Supabase is not configured');
    }

    const { data } = await api.post('/auth/login', {
      email,
      password,
    });
    const { data: sessionData, error } = await supabase.auth.setSession({
      access_token: data.access_token,
      refresh_token: data.refresh_token,
    });
    if (error) throw error;
    setAccessToken(sessionData.session.access_token);
    const { data: profileData } = await api.get('/auth/me');
    setSession(sessionData.session);
    setUser({ ...sessionData.user, profile: profileData.profile, role: profileData.role });
    return sessionData;
  };

  const register = async (email, password, fullName) => {
    if (DEMO_MODE) {
      throw new Error('Supabase is not configured');
    }

    const { data } = await api.post('/auth/register', {
      email,
      password,
      full_name: fullName
    });
    if (!data.access_token || !data.refresh_token) {
      return { needsEmailConfirmation: true };
    }
    const { data: sessionData, error } = await supabase.auth.setSession({
      access_token: data.access_token,
      refresh_token: data.refresh_token,
    });
    if (error) throw error;
    setAccessToken(sessionData.session.access_token);
    const { data: profileData } = await api.get('/auth/me');
    setSession(sessionData.session);
    setUser({ ...sessionData.user, profile: profileData.profile, role: profileData.role });
    return sessionData;
  };

  const logout = async () => {
    if (DEMO_MODE) {
      return;
    }

    try {
      await api.post('/auth/logout');
    } finally {
      setAccessToken(null);
      setSession(null);
      setUser(null);
      await supabase.auth.signOut({ scope: 'local' });
    }
  };

  const refreshProfile = async () => {
    if (DEMO_MODE) return null;
    const { data: profileData } = await api.get('/auth/me');
    setUser(current => current && current.id === profileData.user_id
      ? { ...current, profile: profileData.profile, role: profileData.role }
      : current);
    return profileData.profile;
  };

  const value = {
    user,
    session,
    loading,
    login,
    register,
    logout,
    refreshProfile,
    isDemoMode: DEMO_MODE,
  };

  return (
    <AuthContext.Provider value={value}>
      {!loading && children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
