import React, { createContext, useContext, useState, useEffect, useCallback, ReactNode } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import axios from 'axios';
import { BACKEND_URL } from '../config';

export interface NextPayment {
  seq: number;
  count: number;
  amount: number;
  due_at: string;
  block_at: string;
  overdue: boolean;      // past its due date
  blocking: boolean;     // the ID is paused until it is paid
}

export interface AuthUser {
  id: number;
  username: string;
  email: string;
  role?: string;
  is_owner?: boolean;       // the one admin (ADMIN_USERNAME)
  portal_admin?: boolean;   // a co-admin: may use the admin portal
  signup_type?: 'normal' | 'rented';
  daily_usage?: { applies: boolean; max_analyses: number; max_chars: number; used_analyses: number; used_chars: number } | null;
  is_active?: boolean;
  is_rented?: boolean;
  rent_status?: string;
  rent_expires_at?: string | null;
  rent_days_left?: number | null;
  rent_warning?: string | null;
  rent_amount?: number;
  rent_paid?: boolean;
  rent_plan_name?: string | null;
  rent_max_analyses?: number | null;
  rent_max_chars?: number | null;
  rent_used_analyses?: number;
  rent_used_chars?: number;
  rent_next_payment?: NextPayment | null;   // the earliest unpaid installment of a rented ID
  access_policy?: string;
  access_policy_label?: string;
  access_extras?: string[];
  access_state?: 'active' | 'pending' | 'unpaid' | 'expired' | 'suspended' | 'revoked' | 'disabled';
  access_message?: string | null;
  permissions?: string[];
  can_request_rental?: boolean;
  created_at?: string | null;
}

interface AuthContextType {
  token: string | null;
  user: AuthUser | null;
  login: (token: string, user: AuthUser) => Promise<void>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  can: (permission: string) => boolean;
  isLoading: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const logout = useCallback(async () => {
    setToken(null);
    setUser(null);
    await AsyncStorage.removeItem('auth_token');
    await AsyncStorage.removeItem('auth_user');
  }, []);

  const refreshUserWithToken = useCallback(async (tok: string) => {
    try {
      const res = await axios.get(`${BACKEND_URL}/api/auth/me`, {
        headers: { Authorization: `Bearer ${tok}` },
      });
      setUser(res.data);
      await AsyncStorage.setItem('auth_user', JSON.stringify(res.data));
    } catch (err: any) {
      const status = err?.response?.status;
      if (status === 401 || status === 403) {
        await logout();
      }
    }
  }, [logout]);

  const refreshUser = useCallback(async () => {
    if (token) {
      await refreshUserWithToken(token);
    }
  }, [token, refreshUserWithToken]);

  useEffect(() => {
    (async () => {
      try {
        const savedToken = await AsyncStorage.getItem('auth_token');
        const savedUser = await AsyncStorage.getItem('auth_user');
        if (savedToken) setToken(savedToken);
        if (savedUser) setUser(JSON.parse(savedUser));
        if (savedToken) {
          await refreshUserWithToken(savedToken);
        }
      } catch {}
      setIsLoading(false);
    })();
  }, [refreshUserWithToken]);

  const login = async (newToken: string, newUser: AuthUser) => {
    setToken(newToken);
    setUser(newUser);
    await AsyncStorage.setItem('auth_token', newToken);
    await AsyncStorage.setItem('auth_user', JSON.stringify(newUser));
  };

  // Only decides what the page shows. The server checks every request itself.
  const can = useCallback((permission: string) => !!user?.permissions?.includes(permission), [user]);

  // A refused request (403) can mean that the admin changed this account's access: load it again, so the page shows what is allowed now
  useEffect(() => {
    if (!token) return;
    const id = axios.interceptors.response.use(
      (response) => response,
      (error) => {
        const url: string = error?.config?.url || '';
        if (error?.response?.status === 403 && error?.config?.headers?.Authorization === `Bearer ${token}`
            && !url.includes('/api/auth/')) {
          refreshUserWithToken(token);
        }
        return Promise.reject(error);
      }
    );
    return () => axios.interceptors.response.eject(id);
  }, [token, refreshUserWithToken]);

  // Expired/invalid token: any 401 from an authenticated request logs the user out
  useEffect(() => {
    const id = axios.interceptors.response.use(
      (res) => res,
      (err) => {
        const url: string = err?.config?.url || '';
        if (err?.response?.status === 401 && token && !url.includes('/api/auth/login')) {
          logout();
        }
        return Promise.reject(err);
      }
    );
    return () => axios.interceptors.response.eject(id);
  }, [token, logout]);

  return (
    <AuthContext.Provider value={{ token, user, login, logout, refreshUser, can, isLoading }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
