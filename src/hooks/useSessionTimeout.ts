// =============================================================================
// useSessionTimeout — REQ-01: Auto Logout every 8 hours (1 shift) + Multi-Tab Sync
// =============================================================================

import { useEffect, useRef } from 'react';
import { useRTSASStore } from '../store/useRTSASStore';
import { showToast } from '../components/common/Toast';
import {
  TOKEN_STORAGE_KEY,
  SHIFT_WARNING_BEFORE_MS,
  getRemainingSessionMs,
} from '../utils/authSession';

export interface UseSessionTimeoutOptions {
  /** Called immediately after auto-logout or cross-tab logout so App can redirect away from protected views */
  onSessionExpired?: (reason: 'shift_expired' | 'sync_other_tab') => void;
  /** Polling check interval in ms (default: 30 seconds) */
  checkIntervalMs?: number;
}

export function useSessionTimeout(options: UseSessionTimeoutOptions = {}) {
  const { onSessionExpired, checkIntervalMs = 30_000 } = options;
  const isAuthenticated = useRTSASStore((s) => s.isAuthenticated);
  const warnedTokenRef = useRef<string | null>(null);
  const onExpiredRef = useRef(onSessionExpired);
  onExpiredRef.current = onSessionExpired;

  // 1. Shift Expiry Timer (reads `exp` directly from stored JWT to match Backend 100%)
  useEffect(() => {
    if (!isAuthenticated) {
      warnedTokenRef.current = null;
      return;
    }

    let exactTimerId: ReturnType<typeof setTimeout> | null = null;

    const triggerShiftLogout = () => {
      const store = useRTSASStore.getState();
      if (!store.isAuthenticated) return;
      store.logoutUser('shift_expired');
      showToast('ออกจากระบบอัตโนมัติเนื่องจากครบกำหนดรอบเวร 8 ชั่วโมง', 'warning', 7000);
      onExpiredRef.current?.('shift_expired');
    };

    const checkSession = () => {
      if (typeof localStorage === 'undefined') return;
      const token = localStorage.getItem(TOKEN_STORAGE_KEY);
      if (!token) {
        triggerShiftLogout();
        return;
      }

      const remainingMs = getRemainingSessionMs(token);
      if (remainingMs === null) return;

      if (remainingMs <= 0) {
        triggerShiftLogout();
        return;
      }

      // Show 5-minute pre-expiry warning once per token
      if (remainingMs <= SHIFT_WARNING_BEFORE_MS && warnedTokenRef.current !== token) {
        warnedTokenRef.current = token;
        const minsLeft = Math.max(1, Math.ceil(remainingMs / 60_000));
        showToast(
          `เซสชันเวร 8 ชั่วโมงใกล้หมดอายุในอีก ${minsLeft} นาที กรุณาเตรียมเข้าสู่ระบบใหม่`,
          'warning',
          8000
        );
      }

      // Schedule exact timeout when expiry is within the next polling window
      if (remainingMs <= checkIntervalMs + 1000) {
        if (exactTimerId) clearTimeout(exactTimerId);
        exactTimerId = setTimeout(triggerShiftLogout, remainingMs + 50);
      }
    };

    checkSession();
    const intervalId = window.setInterval(checkSession, checkIntervalMs);

    return () => {
      window.clearInterval(intervalId);
      if (exactTimerId) clearTimeout(exactTimerId);
    };
  }, [isAuthenticated, checkIntervalMs]);

  // 2. Multi-Tab Logout Sync via localStorage `storage` event
  useEffect(() => {
    const handleStorageChange = (e: StorageEvent) => {
      if (e.key !== TOKEN_STORAGE_KEY) return;
      if (!e.newValue && useRTSASStore.getState().isAuthenticated) {
        useRTSASStore.getState().logoutUser('sync_other_tab');
        showToast('ออกจากระบบแล้วจากแท็บอื่นในเครื่องเดียวกัน', 'info', 5000);
        onExpiredRef.current?.('sync_other_tab');
      }
    };

    window.addEventListener('storage', handleStorageChange);
    return () => window.removeEventListener('storage', handleStorageChange);
  }, []);
}
