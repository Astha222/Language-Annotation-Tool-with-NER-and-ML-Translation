import React, { useState, useCallback, useEffect, useRef } from 'react';
import {
  View, Text, TouchableOpacity, StyleSheet, ScrollView,
  TextInput, ActivityIndicator, Platform,
} from 'react-native';
import axios from 'axios';
import { useAuth } from '../context/AuthContext';
import { BACKEND_URL } from '../config';
import AccessPicker, { AccessCatalog } from '../components/AccessPicker';
import AdminUserDetails from '../components/AdminUserDetails';
import AdminGroups from '../components/AdminGroups';
import AdminFiles from '../components/AdminFiles';
import AdminTasks from '../components/AdminTasks';
import AdminSharedWork from '../components/AdminSharedWork';
import AdminPayments from '../components/AdminPayments';
import InstallmentPlanner, { PlanState, newPlan, planPayload } from '../components/InstallmentPlanner';
import { Installment, installmentLabel, istDate, rupee } from '../components/RentPayments';
import { NextPayment } from '../context/AuthContext';

type AdminTab = 'users' | 'groups' | 'files' | 'tasks' | 'sharedwork' | 'requests' | 'payments' | 'logs' | 'annotations';

interface OverviewStats {
  total_users: number;
  active_users: number;
  disabled_users: number;
  admin_users: number;
  rented_active: number;
  rented_expiring_soon: number;
  rented_expired: number;
  rented_suspended: number;
  rented_revoked: number;
  accounts_waiting: number;
  revenue_paid: number;
  revenue_unpaid: number;
  rented_unpaid: number;          // rented IDs closed until an installment is paid
  pending_rent_requests: number;
  total_annotations: number;
  annotations_pending_review: number;
  annotations_approved: number;
  annotations_rejected: number;
  jobs_running: number;
}

interface AdminUser {
  id: number;
  username: string;
  email: string;
  role: string;
  is_active: boolean;
  is_rented: boolean;
  rent_status: string;
  rent_expires_at: string | null;
  rent_days_left: number | null;
  rent_amount: number;
  rent_paid: boolean;
  rent_plan_name: string | null;
  rent_max_analyses: number | null;
  rent_max_chars: number | null;
  rent_used_analyses: number;
  rent_used_chars: number;
  annotation_count: number;
  access_policy: string;
  access_policy_label: string;
  access_extras: string[];
  access_state: string;
  created_at: string | null;
  is_owner?: boolean;       // the one admin
  portal_admin?: boolean;   // a co-admin (given by the owner)
  signup_type?: string;     // normal | rented (what the person chose when registering)
  pending_request?: RentReq | null;   // the ID rent request still waiting for an answer
  rent_next_payment?: NextPayment | null;
  installments?: Installment[];
}

interface RentReq {
  id: number;
  user_id: number;
  username: string | null;
  email: string | null;
  requested_days: number;
  plan_name: string;
  offered_amount: number;
  requested_max_analyses: number | null;
  requested_max_chars: number | null;
  note: string | null;
  status: string;
  admin_note: string | null;
  reviewed_by: string | null;
  created_at: string;
}

interface RentLog {
  id: number;
  user_id: number;
  username: string;
  action: string;
  actor: string;
  duration_days: number | null;
  amount: number | null;
  paid: boolean | null;
  expires_at: string | null;
  details: string | null;
  created_at: string;
}

const USER_FILTERS = [
  { key: 'all',      label: 'All' },
  { key: 'pending',  label: 'Waiting for approval' },
  { key: 'active',   label: 'Active' },
  { key: 'disabled', label: 'Disabled' },
  { key: 'rented',   label: 'Rented IDs' },
  { key: 'expiring', label: 'Expiring ≤3d' },
  { key: 'expired',  label: 'Expired' },
  { key: 'payment',  label: 'Payment due' },
  { key: 'admins',   label: 'Admins' },
];

const DURATION_PRESETS = [7, 15, 30, 90];

export default function AdminScreen() {
  const { token, user: currentAdmin } = useAuth();
  // The owner manages everybody; a co-admin manages normal accounts only (the server checks this too)
  const viewerIsOwner = !!currentAdmin?.is_owner || currentAdmin?.role === 'admin';
  const authHeaders = () => ({ headers: { Authorization: `Bearer ${token}` } });

  const [tab, setTab] = useState<AdminTab>('users');
  const [overview, setOverview] = useState<OverviewStats | null>(null);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [requests, setRequests] = useState<RentReq[]>([]);
  const [logs, setLogs] = useState<RentLog[]>([]);
  const [annotations, setAnnotations] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [detailsId, setDetailsId] = useState<number | null>(null);     // the user whose details are open
  const [sharedOpen, setSharedOpen] = useState<number | null>(null);   // a shared copy to open in "Shared work"
  const [version, setVersion] = useState(0);                            // makes the open details load again

  const [search, setSearch] = useState('');
  const [userFilter, setUserFilter] = useState('all');
  const [reqFilter, setReqFilter] = useState('pending');
  const [annFilter, setAnnFilter] = useState('all');

  const [toast, setToast] = useState<{ msg: string; type: 'success' | 'error' | 'info' } | null>(null);
  const [generatedCreds, setGeneratedCreds] = useState<{ username: string; password: string; plan: string } | null>(null);

  // Create user / Generate Rental ID modal
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [cUsername, setCUsername] = useState('');
  const [cEmail, setCEmail] = useState('');
  const [cPassword, setCPassword] = useState('');
  const [cIsRented, setCIsRented] = useState(true);
  const [cDays, setCDays] = useState('30');
  const [cPlan, setCPlan] = useState('Standard 30 Days');
  const [cAmount, setCAmount] = useState('499');
  const [cPay, setCPay] = useState<PlanState>(newPlan());
  const [cMaxAnalyses, setCMaxAnalyses] = useState('100');
  const [cMaxChars, setCMaxChars] = useState('');
  const [cPolicy, setCPolicy] = useState('');
  const [cExtras, setCExtras] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);

  // Grant / Renew Rent modal
  const [rentTarget, setRentTarget] = useState<AdminUser | null>(null);
  const [rMode, setRMode] = useState<'set' | 'extend'>('extend');
  const [rDays, setRDays] = useState('30');
  const [rPlan, setRPlan] = useState('Standard 30 Days');
  const [rAmount, setRAmount] = useState('499');
  const [rPay, setRPay] = useState<PlanState>(newPlan());
  const [rMaxAnalyses, setRMaxAnalyses] = useState('');
  const [rMaxChars, setRMaxChars] = useState('');
  const [rResetUsage, setRResetUsage] = useState(false);
  const [rPolicy, setRPolicy] = useState('');
  const [rExtras, setRExtras] = useState<string[]>([]);
  const [rNote, setRNote] = useState('');          // message to the user on the request this form answers

  // Access policies (from the server) and the Approve / Access modal
  const [catalog, setCatalog] = useState<AccessCatalog | null>(null);
  const [accessTarget, setAccessTarget] = useState<AdminUser | null>(null);
  const [aPolicy, setAPolicy] = useState('');
  const [aExtras, setAExtras] = useState<string[]>([]);

  // Edit User modal
  const [editTarget, setEditTarget] = useState<AdminUser | null>(null);
  const [eEmail, setEEmail] = useState('');
  const [eActive, setEActive] = useState(true);
  const [eNewPassword, setENewPassword] = useState('');

  // Decide Request modal
  const [decideTarget, setDecideTarget] = useState<RentReq | null>(null);
  const [dDecision, setDDecision] = useState<'approved' | 'rejected'>('approved');
  const [dDays, setDDays] = useState('30');
  const [dAmount, setDAmount] = useState('0');
  const [dPay, setDPay] = useState<PlanState>(newPlan());
  const [dMaxAnalyses, setDMaxAnalyses] = useState('');
  const [dMaxChars, setDMaxChars] = useState('');
  const [dNote, setDNote] = useState('');
  const [dPolicy, setDPolicy] = useState('');
  const [dExtras, setDExtras] = useState<string[]>([]);

  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const showToast = (msg: string, type: 'success' | 'error' | 'info' = 'info') => {
    setToast({ msg, type });
    if (toastTimer.current) clearTimeout(toastTimer.current);      // the timer of an earlier message must not hide this one
    toastTimer.current = setTimeout(() => setToast(null), 3500);
  };
  useEffect(() => () => { if (toastTimer.current) clearTimeout(toastTimer.current); }, []);

  const copyCreds = async (text: string) => {
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard) {
        await navigator.clipboard.writeText(text);
        showToast('Credentials copied!', 'success');
      }
    } catch { showToast('Copy failed', 'error'); }
  };

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [ovRes, uRes, rRes, lRes, aRes] = await Promise.all([
        axios.get(`${BACKEND_URL}/api/admin/overview`, authHeaders()),
        axios.get(`${BACKEND_URL}/api/admin/users?search=${encodeURIComponent(search)}&filter=${userFilter}`, authHeaders()),
        axios.get(`${BACKEND_URL}/api/admin/rental-requests?status=${reqFilter}`, authHeaders()),
        axios.get(`${BACKEND_URL}/api/admin/rental-logs?limit=80`, authHeaders()),
        axios.get(`${BACKEND_URL}/api/admin/annotations?review_status=${annFilter}&limit=40`, authHeaders()),
      ]);
      setOverview(ovRes.data);
      setUsers(uRes.data.users || []);
      setRequests(rRes.data.requests || []);
      setLogs(lRes.data.logs || []);
      setAnnotations(aRes.data.items || []);
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Failed to load admin data', 'error');
    } finally {
      setLoading(false);
    }
  }, [token, search, userFilter, reqFilter, annFilter]);

  useEffect(() => { loadAll(); }, [loadAll]);

  useEffect(() => {
    axios.get(`${BACKEND_URL}/api/admin/access-policies`, authHeaders())
      .then((r) => setCatalog(r.data))
      .catch(() => showToast('Failed to load the access policies', 'error'));
  }, [token]);

  // ── Approve an account / change its access ────────────────
  const openAccessModal = (u: AdminUser) => {
    setAccessTarget(u);
    setAPolicy(u.access_policy === 'none' ? '' : u.access_policy);
    setAExtras(u.access_extras || []);
  };

  const handleSaveAccess = async () => {
    if (!accessTarget) return;
    if (!aPolicy) { showToast('Choose a policy first', 'error'); return; }
    setSaving(true);
    try {
      await axios.patch(
        `${BACKEND_URL}/api/admin/users/${accessTarget.id}/access`,
        { access_policy: aPolicy, access_extras: aExtras },
        authHeaders(),
      );
      setAccessTarget(null);
      setVersion((v) => v + 1);
      showToast(`Access updated for @${accessTarget.username}`, 'success');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Access update failed', 'error');
    } finally { setSaving(false); }
  };

  // ── Create User / Generate Rental ID ──────────────────────
  const handleCreateUser = async () => {
    if (!cUsername.trim()) { showToast('Username is required', 'error'); return; }
    setSaving(true);
    try {
      const res = await axios.post(
        `${BACKEND_URL}/api/admin/users`,
        {
          username: cUsername.trim(),
          email: cEmail.trim() || null,
          password: cPassword.trim() || null,
          is_rented: cIsRented,
          duration_days: parseInt(cDays, 10) || 30,
          plan_name: cPlan.trim() || `${cDays} Days`,
          ...planPayload(cAmount, cPay),
          rent_max_analyses: cMaxAnalyses.trim() ? parseInt(cMaxAnalyses, 10) : null,
          rent_max_chars: cMaxChars.trim() ? parseInt(cMaxChars, 10) : null,
          access_policy: cPolicy || 'none',
          access_extras: cExtras,
        },
        authHeaders(),
      );
      setGeneratedCreds({
        username: res.data.user.username,
        password: res.data.generated_password,
        plan: cIsRented ? `${cDays} Days Rental` : 'USER',
      });
      setShowCreateModal(false);
      setCUsername(''); setCEmail(''); setCPassword(''); setCPolicy(''); setCExtras([]);
      showToast(cIsRented ? 'Rental ID generated!' : 'User created!', 'success');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Create failed', 'error');
    } finally { setSaving(false); }
  };

  // ── Co-admins (owner only) ────────────────────────────────
  const handleTogglePortal = async (u: AdminUser) => {
    const give = !u.portal_admin;
    if (give && Platform.OS === 'web' && typeof window !== 'undefined' && !window.confirm(
      `Make @${u.username} a co-admin?\n\nA co-admin can approve and manage normal accounts, files, tasks and shared work. ` +
      'Only you can open or change admin accounts, and you can remove this at any time.')) return;
    try {
      await axios.patch(`${BACKEND_URL}/api/admin/users/${u.id}/portal`, { portal_admin: give }, authHeaders());
      showToast(give ? `@${u.username} is now a co-admin` : `@${u.username} is no longer a co-admin`, 'success');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Update failed', 'error');
    }
  };

  // ── User Account Actions ──────────────────────────────────
  const handleToggleActive = async (u: AdminUser) => {
    try {
      await axios.patch(`${BACKEND_URL}/api/admin/users/${u.id}`, { is_active: !u.is_active }, authHeaders());
      showToast(u.is_active ? `Disabled @${u.username}` : `Enabled @${u.username}`, 'info');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Update failed', 'error');
    }
  };

  const openEditModal = (u: AdminUser) => {
    setEditTarget(u);
    setEEmail(u.email);
    setEActive(u.is_active);
    setENewPassword('');
  };

  const handleSaveEditUser = async () => {
    if (!editTarget) return;
    setSaving(true);
    try {
      await axios.patch(
        `${BACKEND_URL}/api/admin/users/${editTarget.id}`,
        {
          email: eEmail.trim(),
          is_active: eActive,
          new_password: eNewPassword.trim() || null,
        },
        authHeaders(),
      );
      setEditTarget(null);
      showToast('User updated', 'success');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Update failed', 'error');
    } finally { setSaving(false); }
  };

  // ── Rental Actions ────────────────────────────────────────
  const openRentModal = (u: AdminUser) => {
    setRentTarget(u);
    setRMode(u.is_rented && u.rent_status === 'active' ? 'extend' : 'set');
    setRDays('30');
    setRPlan(u.rent_plan_name || 'Standard 30 Days');
    setRAmount(String(u.rent_amount ?? 499));
    setRPay(newPlan());
    setRMaxAnalyses(u.rent_max_analyses ? String(u.rent_max_analyses) : '100');
    setRMaxChars(u.rent_max_chars ? String(u.rent_max_chars) : '');
    setRResetUsage(false);
    setRPolicy(u.access_policy === 'none' ? '' : u.access_policy);
    setRExtras(u.access_extras || []);
    setRNote('');
    if (u.pending_request) fillFromRequest(u.pending_request, u);   // start from what the user asked for
  };

  // Fill the form with the user's request; the admin can keep it or change any field
  const fillFromRequest = (r: RentReq, u: AdminUser | null = rentTarget) => {
    setRDays(String(r.requested_days));
    setRPlan(r.plan_name || `${r.requested_days} Days`);
    if (r.offered_amount > 0) setRAmount(String(r.offered_amount));
    if (r.requested_max_analyses) setRMaxAnalyses(String(r.requested_max_analyses));
    else setRMaxAnalyses(u?.rent_max_analyses ? String(u.rent_max_analyses) : '100');
    setRMaxChars(r.requested_max_chars ? String(r.requested_max_chars) : (u?.rent_max_chars ? String(u.rent_max_chars) : ''));
  };

  const rejectFromRentModal = () => {
    const r = rentTarget?.pending_request;
    if (!r) return;
    setRentTarget(null);
    openDecideModal(r, 'rejected');
  };

  const handleSaveRent = async () => {
    if (!rentTarget) return;
    setSaving(true);
    try {
      await axios.post(
        `${BACKEND_URL}/api/admin/users/${rentTarget.id}/rent`,
        {
          duration_days: parseInt(rDays, 10) || 30,
          mode: rMode,
          plan_name: rPlan.trim() || `${rDays} Days`,
          ...planPayload(rAmount, rPay),
          rent_max_analyses: rMaxAnalyses.trim() ? parseInt(rMaxAnalyses, 10) : 0,
          rent_max_chars: rMaxChars.trim() ? parseInt(rMaxChars, 10) : 0,
          reset_usage: rResetUsage,
          ...(rPolicy ? { access_policy: rPolicy, access_extras: rExtras } : {}),
          ...(rentTarget.pending_request ? { request_id: rentTarget.pending_request.id, admin_note: rNote.trim() || null } : {}),
        },
        authHeaders(),
      );
      setRentTarget(null);
      showToast(rentTarget.pending_request ? `Request approved for @${rentTarget.username}` : `Rental updated for @${rentTarget.username}`, 'success');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Rental update failed', 'error');
    } finally { setSaving(false); }
  };

  const handleTogglePaid = async (u: AdminUser) => {
    try {
      await axios.patch(`${BACKEND_URL}/api/admin/users/${u.id}/rent`, { rent_paid: !u.rent_paid }, authHeaders());
      showToast(u.rent_paid ? 'Marked Unpaid' : 'Marked Paid', 'success');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Failed to update payment', 'error');
    }
  };

  const handleRevokeRent = async (u: AdminUser) => {
    try {
      await axios.patch(`${BACKEND_URL}/api/admin/users/${u.id}/rent`, { action: 'revoke' }, authHeaders());
      showToast(`Revoked rental on @${u.username}`, 'info');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Revoke failed', 'error');
    }
  };

  // ── Rent Requests Decision ────────────────────────────────
  const openDecideModal = (r: RentReq, decision: 'approved' | 'rejected') => {
    setDecideTarget(r);
    setDDecision(decision);
    setDDays(String(r.requested_days));
    setDAmount(String(r.offered_amount));
    setDPay(newPlan());
    setDMaxAnalyses(r.requested_max_analyses ? String(r.requested_max_analyses) : '100');
    setDMaxChars(r.requested_max_chars ? String(r.requested_max_chars) : '');
    setDNote('');
    setDPolicy('');
    setDExtras([]);
  };

  const handleDecideSubmit = async () => {
    if (!decideTarget) return;
    setSaving(true);
    try {
      await axios.post(
        `${BACKEND_URL}/api/admin/rental-requests/${decideTarget.id}/decide`,
        {
          decision: dDecision,
          duration_days: parseInt(dDays, 10) || decideTarget.requested_days,
          ...planPayload(dAmount, dPay),
          rent_max_analyses: dMaxAnalyses.trim() ? parseInt(dMaxAnalyses, 10) : 0,
          rent_max_chars: dMaxChars.trim() ? parseInt(dMaxChars, 10) : 0,
          admin_note: dNote.trim() || null,
          ...(dPolicy ? { access_policy: dPolicy, access_extras: dExtras } : {}),
        },
        authHeaders(),
      );
      setDecideTarget(null);
      showToast(`Request ${dDecision}`, dDecision === 'approved' ? 'success' : 'info');
      await loadAll();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Decision failed', 'error');
    } finally { setSaving(false); }
  };

  return (
    <View style={styles.root}>
      <ScrollView contentContainerStyle={styles.container}>
        {toast ? (
          <View style={[styles.toast, { backgroundColor: toast.type === 'success' ? '#16a34a' : toast.type === 'error' ? '#dc2626' : '#7c3aed' }]}>
            <Text style={styles.toastText}>{toast.msg}</Text>
          </View>
        ) : null}

        {generatedCreds ? (
          <View style={styles.credsBanner}>
            <View style={{ flex: 1 }}>
              <Text style={styles.credsTitle}>New Account / Rental ID Ready ({generatedCreds.plan})</Text>
              <Text style={styles.credsText}>Username: {generatedCreds.username}   |   Password: {generatedCreds.password}</Text>
            </View>
            <TouchableOpacity style={styles.credsCopyBtn} onPress={() => copyCreds(`Username: ${generatedCreds.username}\nPassword: ${generatedCreds.password}`)}>
              <Text style={styles.credsCopyText}>Copy</Text>
            </TouchableOpacity>
            <TouchableOpacity onPress={() => setGeneratedCreds(null)} style={{ marginLeft: 8 }}>
              <Text style={{ color: '#6d28d9', fontWeight: '800' }}>✕</Text>
            </TouchableOpacity>
          </View>
        ) : null}

        {/* KPI Overview Strip */}
        {overview ? (
          <View style={styles.kpiGrid}>
            <View style={styles.kpiCard}>
              <Text style={styles.kpiLabel}>Users</Text>
              <Text style={styles.kpiValue}>{overview.total_users}</Text>
              <Text style={styles.kpiSub}>
                {overview.accounts_waiting} waiting for approval · {overview.disabled_users} disabled
              </Text>
            </View>
            <View style={styles.kpiCard}>
              <Text style={styles.kpiLabel}>Rented IDs</Text>
              <Text style={[styles.kpiValue, { color: '#7c3aed' }]}>{overview.rented_active}</Text>
              <Text style={styles.kpiSub}>
                {overview.rented_unpaid ? `${overview.rented_unpaid} waiting for payment · ` : ''}{overview.rented_expiring_soon} expiring ≤3d · {overview.rented_expired} expired · {overview.rented_revoked} revoked
              </Text>
            </View>
            <View style={styles.kpiCard}>
              <Text style={styles.kpiLabel}>Rent Requests</Text>
              <Text style={[styles.kpiValue, { color: overview.pending_rent_requests > 0 ? '#ec4899' : '#1e1b4b' }]}>
                {overview.pending_rent_requests}
              </Text>
              <Text style={styles.kpiSub}>Pending approval</Text>
            </View>
            <View style={styles.kpiCard}>
              <Text style={styles.kpiLabel}>Rent Revenue</Text>
              <Text style={[styles.kpiValue, { color: '#16a34a' }]}>₹{overview.revenue_paid}</Text>
              <Text style={styles.kpiSub}>₹{overview.revenue_unpaid} unpaid due</Text>
            </View>
            <View style={styles.kpiCard}>
              <Text style={styles.kpiLabel}>Annotations</Text>
              <Text style={styles.kpiValue}>{overview.total_annotations}</Text>
              <Text style={styles.kpiSub}>
                {overview.annotations_approved} ✓ · {overview.annotations_pending_review} pending · {overview.annotations_rejected} ✕
              </Text>
            </View>
          </View>
        ) : null}

        {/* Admin Sub-tabs */}
        <View style={styles.tabRow}>
          <TouchableOpacity style={[styles.tabBtn, tab === 'users' && styles.tabBtnActive]} onPress={() => { setDetailsId(null); setTab('users'); }}>
            <Text style={[styles.tabBtnText, tab === 'users' && styles.tabBtnTextActive]}>Users & IDs ({users.length})</Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.tabBtn, tab === 'groups' && styles.tabBtnActive]} onPress={() => setTab('groups')}>
            <Text style={[styles.tabBtnText, tab === 'groups' && styles.tabBtnTextActive]}>Groups</Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.tabBtn, tab === 'files' && styles.tabBtnActive]} onPress={() => setTab('files')}>
            <Text style={[styles.tabBtnText, tab === 'files' && styles.tabBtnTextActive]}>Files</Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.tabBtn, tab === 'tasks' && styles.tabBtnActive]} onPress={() => setTab('tasks')}>
            <Text style={[styles.tabBtnText, tab === 'tasks' && styles.tabBtnTextActive]}>Tasks</Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.tabBtn, tab === 'sharedwork' && styles.tabBtnActive]} onPress={() => { setSharedOpen(null); setTab('sharedwork'); }}>
            <Text style={[styles.tabBtnText, tab === 'sharedwork' && styles.tabBtnTextActive]}>Shared work</Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.tabBtn, tab === 'requests' && styles.tabBtnActive]} onPress={() => setTab('requests')}>
            <Text style={[styles.tabBtnText, tab === 'requests' && styles.tabBtnTextActive]}>
              Rent Requests {overview?.pending_rent_requests ? `(${overview.pending_rent_requests})` : ''}
            </Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.tabBtn, tab === 'payments' && styles.tabBtnActive]} onPress={() => setTab('payments')}>
            <Text style={[styles.tabBtnText, tab === 'payments' && styles.tabBtnTextActive]}>
              Payments {overview?.rented_unpaid ? `(${overview.rented_unpaid} waiting)` : ''}
            </Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.tabBtn, tab === 'logs' && styles.tabBtnActive]} onPress={() => setTab('logs')}>
            <Text style={[styles.tabBtnText, tab === 'logs' && styles.tabBtnTextActive]}>Rental Logs</Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.tabBtn, tab === 'annotations' && styles.tabBtnActive]} onPress={() => setTab('annotations')}>
            <Text style={[styles.tabBtnText, tab === 'annotations' && styles.tabBtnTextActive]}>All Outputs</Text>
          </TouchableOpacity>
          <TouchableOpacity style={styles.refreshBtn} onPress={() => { loadAll(); setVersion((v) => v + 1); }}>
            <Text style={styles.refreshBtnText}>{loading ? '…' : '↺ Refresh'}</Text>
          </TouchableOpacity>
        </View>

        {/* GROUPS */}
        {tab === 'groups' ? <AdminGroups key={version} token={token} showToast={showToast} /> : null}
        {tab === 'files' ? <AdminFiles key={version} token={token} showToast={showToast} /> : null}
        {tab === 'tasks' ? <AdminTasks key={version} token={token} showToast={showToast} onShared={(id) => { setSharedOpen(id); setTab('sharedwork'); }} /> : null}
        {tab === 'payments' ? <AdminPayments key={version} token={token} showToast={showToast} onChanged={loadAll} /> : null}
        {tab === 'sharedwork' ? <AdminSharedWork key={version} token={token} showToast={showToast} openId={sharedOpen} /> : null}

        {/* ONE USER'S DETAILS */}
        {tab === 'users' && detailsId !== null ? (
          <AdminUserDetails
            key={detailsId}
            userId={detailsId}
            token={token}
            isSelf={detailsId === currentAdmin?.id}
            version={version}
            onBack={() => setDetailsId(null)}
            onChanged={loadAll}
            onAccess={openAccessModal}
            showToast={showToast}
          />
        ) : null}

        {/* TAB 1: USERS & IDs */}
        {tab === 'users' && detailsId === null ? (
          <View>
            <View style={styles.toolbar}>
              <TextInput
                style={styles.searchInput}
                placeholder="Search username or email…"
                placeholderTextColor="#a78bfa"
                value={search}
                onChangeText={setSearch}
              />
              <TouchableOpacity
                style={styles.generateBtn}
                onPress={() => { setCIsRented(true); setCPay(newPlan()); setShowCreateModal(true); }}
              >
                <Text style={styles.generateBtnText}>+ Generate Rental ID / User</Text>
              </TouchableOpacity>
            </View>

            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 12, flexGrow: 0 }}>
              <View style={styles.filterRow}>
                {USER_FILTERS.map((f) => (
                  <TouchableOpacity
                    key={f.key}
                    style={[styles.filterPill, userFilter === f.key && styles.filterPillActive]}
                    onPress={() => setUserFilter(f.key)}
                  >
                    <Text style={[styles.filterPillText, userFilter === f.key && styles.filterPillTextActive]}>{f.label}</Text>
                  </TouchableOpacity>
                ))}
              </View>
            </ScrollView>

            {loading && users.length === 0 ? (
              <ActivityIndicator color="#7c3aed" style={{ marginTop: 30 }} />
            ) : users.length === 0 ? (
              <View style={styles.emptyBox}><Text style={styles.emptyText}>No matching users found.</Text></View>
            ) : (
              users.map((u) => {
                const isSelf = u.id === currentAdmin?.id;
                const locked = (u.role === 'admin' || !!u.portal_admin) && !viewerIsOwner;   // the owner's or a co-admin's account
                const expiringSoon = u.is_rented && u.rent_status === 'active' && u.rent_days_left !== null && u.rent_days_left <= 3;
                return (
                  <View key={u.id} style={styles.card}>
                    <View style={styles.cardTop}>
                      <View style={styles.userTitleRow}>
                        <View style={styles.avatar}>
                          <Text style={styles.avatarText}>{u.username.slice(0, 2).toUpperCase()}</Text>
                        </View>
                        <View style={{ flex: 1 }}>
                          <View style={styles.badgeRow}>
                            <TouchableOpacity onPress={() => { if (!locked) setDetailsId(u.id); }} disabled={locked}>
                              <Text style={[styles.username, !locked && { textDecorationLine: 'underline' }]}>@{u.username}</Text>
                            </TouchableOpacity>
                            <View style={[styles.badge, u.role === 'admin' || u.portal_admin ? styles.badgeAdmin : styles.badgeUser]}>
                              <Text style={[styles.badgeText, u.role === 'admin' || u.portal_admin ? styles.textAdmin : styles.textUser]}>
                                {u.role === 'admin' ? 'OWNER' : u.portal_admin ? 'CO-ADMIN' : 'USER'}
                              </Text>
                            </View>
                            <View style={[styles.badge, u.is_active ? styles.badgeGreen : styles.badgePink]}>
                              <Text style={[styles.badgeText, u.is_active ? styles.textGreen : styles.textPink]}>
                                {u.is_active ? 'ACTIVE' : 'DISABLED'}
                              </Text>
                            </View>
                            {u.role !== 'admin' ? (
                              <View style={[styles.badge, u.access_state === 'pending' ? styles.badgeAmber : styles.badgeViolet]}>
                                <Text style={[styles.badgeText, u.access_state === 'pending' ? styles.textAmber : styles.textViolet]}>
                                  {u.access_state === 'pending' ? (u.signup_type === 'rented' ? 'RENTED ID REQUESTED' : 'WAITING FOR APPROVAL')
                                    : `${u.access_policy_label}${u.access_extras.length ? ` +${u.access_extras.length}` : ''}`}
                                </Text>
                              </View>
                            ) : null}
                            {u.is_rented ? (
                              <View style={[styles.badge, u.rent_status === 'active' ? (expiringSoon ? styles.badgeAmber : styles.badgeViolet) : styles.badgePink]}>
                                <Text style={[styles.badgeText, u.rent_status === 'active' ? (expiringSoon ? styles.textAmber : styles.textViolet) : styles.textPink]}>
                                  RENTED · {u.rent_status === 'unpaid' ? 'PAYMENT DUE' : u.rent_status.toUpperCase()}
                                </Text>
                              </View>
                            ) : null}
                          </View>
                          <Text style={styles.email}>{u.email} · {u.annotation_count} annotations</Text>
                        </View>
                      </View>
                    </View>

                    {u.pending_request ? (
                      <View style={styles.requestBar}>
                        <Text style={styles.requestText}>
                          Asked for an ID: <Text style={styles.bold}>{u.pending_request.requested_days} days</Text>
                          {u.pending_request.offered_amount > 0 ? ` · offers ₹${u.pending_request.offered_amount}` : ''}
                          {u.pending_request.requested_max_analyses ? ` · ${u.pending_request.requested_max_analyses} analyses` : ''}
                          {u.pending_request.note ? ` · "${u.pending_request.note}"` : ''}
                        </Text>
                      </View>
                    ) : null}

                    {u.is_rented ? (
                      <View style={styles.rentInfoBar}>
                        <Text style={styles.rentInfoText}>
                          Plan: <Text style={styles.bold}>{u.rent_plan_name || 'Custom'}</Text> ·{' '}
                          {u.rent_days_left !== null ? `${u.rent_days_left}d left` : '—'}
                          {u.rent_expires_at ? ` (until ${new Date(u.rent_expires_at).toLocaleDateString()})` : ''}
                        </Text>
                        <Text style={styles.rentInfoText}>
                          Amount: <Text style={styles.bold}>₹{u.rent_amount}</Text> ({u.rent_paid ? 'Paid ✓' : 'Unpaid'}) ·{' '}
                          Usage: {u.rent_used_analyses}{u.rent_max_analyses ? `/${u.rent_max_analyses}` : ''} analyses ·{' '}
                          {u.rent_used_chars.toLocaleString()}{u.rent_max_chars ? `/${u.rent_max_chars.toLocaleString()}` : ''} chars
                        </Text>
                        {u.installments && u.installments.length ? (() => {
                          const cur = u.installments.filter((i) => i.plan_no === u.installments![0].plan_no);
                          const n = u.rent_next_payment;
                          return (
                            <Text style={[styles.rentInfoText, n?.blocking ? { color: '#be185d' } : null]}>
                              {`Payments: ${cur.filter((i) => i.status === 'paid').length}/${cur.length} paid`}
                              {n ? ` · next ${installmentLabel(n)} ${rupee(n.amount)} ${n.blocking ? '(ID waiting for it)' : n.overdue ? `overdue since ${istDate(n.due_at)}` : `due ${istDate(n.due_at)}`}` : ' · nothing due'}
                            </Text>
                          );
                        })() : null}
                      </View>
                    ) : null}

                    {locked ? (
                      <Text style={styles.email}>Only the owner can open or change this account.</Text>
                    ) : (
                    <View style={styles.actionRow}>
                      {viewerIsOwner && u.role !== 'admin' && u.is_active ? (
                        <TouchableOpacity style={styles.actViolet} onPress={() => handleTogglePortal(u)}>
                          <Text style={styles.actVioletText}>{u.portal_admin ? 'Remove co-admin' : 'Make co-admin'}</Text>
                        </TouchableOpacity>
                      ) : null}
                      <TouchableOpacity style={styles.actGhost} onPress={() => setDetailsId(u.id)}>
                        <Text style={styles.actGhostText}>Details</Text>
                      </TouchableOpacity>
                      {u.role !== 'admin' ? (
                        <TouchableOpacity style={u.access_state === 'pending' ? styles.actGreen : styles.actGhost} onPress={() => openAccessModal(u)}>
                          <Text style={u.access_state === 'pending' ? styles.actGreenText : styles.actGhostText}>
                            {u.access_state === 'pending' ? 'Approve…' : 'Access'}
                          </Text>
                        </TouchableOpacity>
                      ) : null}
                      {u.role !== 'admin' ? (
                        <TouchableOpacity style={styles.actViolet} onPress={() => openRentModal(u)}>
                          <Text style={styles.actVioletText}>
                            {u.pending_request ? `Review request (${u.pending_request.requested_days}d)` : u.is_rented ? 'Rent / Renew' : 'Rent ID'}
                          </Text>
                        </TouchableOpacity>
                      ) : null}
                      {u.is_rented ? (
                        <>
                          <TouchableOpacity style={u.rent_paid ? styles.actGreen : styles.actAmber} onPress={() => handleTogglePaid(u)}>
                            <Text style={u.rent_paid ? styles.actGreenText : styles.actAmberText}>
                              {u.rent_paid ? '✓ Paid' : u.rent_next_payment ? 'Mark all paid' : 'Mark Paid'}
                            </Text>
                          </TouchableOpacity>
                          {u.rent_status !== 'revoked' ? (
                            <TouchableOpacity style={styles.actGhost} onPress={() => handleRevokeRent(u)}>
                              <Text style={styles.actGhostText}>Revoke Rent</Text>
                            </TouchableOpacity>
                          ) : null}
                        </>
                      ) : null}
                      <TouchableOpacity style={styles.actGhost} onPress={() => openEditModal(u)}>
                        <Text style={styles.actGhostText}>Edit Account</Text>
                      </TouchableOpacity>
                      {!isSelf ? (
                        <>
                          <TouchableOpacity style={u.is_active ? styles.actAmber : styles.actGreen} onPress={() => handleToggleActive(u)}>
                            <Text style={u.is_active ? styles.actAmberText : styles.actGreenText}>
                              {u.is_active ? 'Disable' : 'Enable'}
                            </Text>
                          </TouchableOpacity>
                        </>
                      ) : null}
                    </View>
                    )}
                  </View>
                );
              })
            )}
          </View>
        ) : null}

        {/* TAB 2: RENT REQUESTS */}
        {tab === 'requests' ? (
          <View>
            <View style={styles.filterRow}>
              {(['pending', 'approved', 'rejected', 'all'] as const).map((st) => (
                <TouchableOpacity
                  key={st}
                  style={[styles.filterPill, reqFilter === st && styles.filterPillActive]}
                  onPress={() => setReqFilter(st)}
                >
                  <Text style={[styles.filterPillText, reqFilter === st && styles.filterPillTextActive]}>
                    {st.toUpperCase()}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
            <View style={{ height: 10 }} />
            {requests.length === 0 ? (
              <View style={styles.emptyBox}><Text style={styles.emptyText}>No {reqFilter} rent requests.</Text></View>
            ) : (
              requests.map((r) => (
                <View key={r.id} style={styles.card}>
                  <View style={styles.badgeRow}>
                    <Text style={styles.username}>#{r.id} · @{r.username || `user_${r.user_id}`}</Text>
                    <View style={[styles.badge, r.status === 'approved' ? styles.badgeGreen : r.status === 'rejected' ? styles.badgePink : styles.badgeAmber]}>
                      <Text style={[styles.badgeText, r.status === 'approved' ? styles.textGreen : r.status === 'rejected' ? styles.textPink : styles.textAmber]}>
                        {r.status.toUpperCase()}
                      </Text>
                    </View>
                  </View>
                  <Text style={styles.email}>
                    Plan: {r.plan_name} · {r.requested_days} days · Offered ₹{r.offered_amount}
                    {r.requested_max_analyses ? ` · ${r.requested_max_analyses} analyses` : ''}
                    {r.requested_max_chars ? ` · ${r.requested_max_chars.toLocaleString()} chars` : ''}
                  </Text>
                  {r.note ? <Text style={styles.noteLine}>User note: {r.note}</Text> : null}
                  {r.admin_note ? <Text style={styles.noteLine}>Admin note: {r.admin_note}</Text> : null}
                  {r.status === 'pending' ? (
                    <View style={styles.actionRow}>
                      <TouchableOpacity style={styles.actGreen} onPress={() => openDecideModal(r, 'approved')}>
                        <Text style={styles.actGreenText}>✓ Approve & Activate</Text>
                      </TouchableOpacity>
                      <TouchableOpacity style={styles.actPink} onPress={() => openDecideModal(r, 'rejected')}>
                        <Text style={styles.actPinkText}>✕ Reject</Text>
                      </TouchableOpacity>
                    </View>
                  ) : null}
                </View>
              ))
            )}
          </View>
        ) : null}

        {/* TAB 3: RENTAL LOGS */}
        {tab === 'logs' ? (
          <View>
            {logs.length === 0 ? (
              <View style={styles.emptyBox}><Text style={styles.emptyText}>No rental activity logged yet.</Text></View>
            ) : (
              logs.map((l) => (
                <View key={l.id} style={styles.logCard}>
                  <View style={styles.badgeRow}>
                    <View style={[styles.badge, styles.badgeViolet]}>
                      <Text style={[styles.badgeText, styles.textViolet]}>{l.action.replace('_', ' ').toUpperCase()}</Text>
                    </View>
                    <Text style={styles.username}>@{l.username}</Text>
                    <Text style={styles.logDate}>{new Date(l.created_at).toLocaleString()}</Text>
                  </View>
                  <Text style={styles.email}>
                    By @{l.actor}
                    {l.duration_days ? ` · ${l.duration_days}d` : ''}
                    {l.amount !== null && l.amount !== undefined ? ` · ₹${l.amount}` : ''}
                    {l.paid !== null && l.paid !== undefined ? ` (${l.paid ? 'Paid' : 'Unpaid'})` : ''}
                  </Text>
                  {l.details ? <Text style={styles.noteLine}>{l.details}</Text> : null}
                </View>
              ))
            )}
          </View>
        ) : null}

        {/* TAB 4: ALL ANNOTATIONS */}
        {tab === 'annotations' ? (
          <View>
            <View style={styles.filterRow}>
              {(['all', 'pending', 'approved', 'rejected'] as const).map((st) => (
                <TouchableOpacity
                  key={st}
                  style={[styles.filterPill, annFilter === st && styles.filterPillActive]}
                  onPress={() => setAnnFilter(st)}
                >
                  <Text style={[styles.filterPillText, annFilter === st && styles.filterPillTextActive]}>
                    {st.toUpperCase()}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
            <View style={{ height: 10 }} />
            {annotations.length === 0 ? (
              <View style={styles.emptyBox}><Text style={styles.emptyText}>No outputs found.</Text></View>
            ) : (
              annotations.map((a) => (
                <View key={a.id} style={styles.card}>
                  <View style={styles.badgeRow}>
                    <Text style={styles.username}>#{a.id} · @{a.username}</Text>
                    <View style={[styles.badge, a.review_status === 'approved' ? styles.badgeGreen : a.review_status === 'rejected' ? styles.badgePink : styles.badgeAmber]}>
                      <Text style={[styles.badgeText, a.review_status === 'approved' ? styles.textGreen : a.review_status === 'rejected' ? styles.textPink : styles.textAmber]}>
                        {(a.review_status || 'pending').toUpperCase()}
                      </Text>
                    </View>
                    <Text style={styles.email}>{a.source_lang} → {a.target_lang}</Text>
                    {typeof a.checked_percent === 'number' ? <Text style={[styles.email, styles.textGreen]}>{`✓ ${a.checked_percent}% checked`}</Text> : null}
                  </View>
                  <Text style={styles.noteLine} numberOfLines={2}>{a.original_text}</Text>
                  {a.translated_text ? <Text style={[styles.email, { marginTop: 4 }]} numberOfLines={2}>→ {a.translated_text}</Text> : null}
                  <TouchableOpacity style={[styles.filterPill, { alignSelf: 'flex-start', marginTop: 8 }]}
                    onPress={async () => {
                      try {
                        const r = await axios.post(`${BACKEND_URL}/api/admin/shared-annotations`, { annotation_id: a.id, title: `Example #${a.id}` }, authHeaders());
                        showToast('A copy was made. Now choose who gets it.', 'success');
                        setSharedOpen(r.data.id); setTab('sharedwork');
                      } catch (err: any) { showToast(err?.response?.data?.detail || 'Could not share it', 'error'); }
                    }}>
                    <Text style={styles.filterPillText}>Share as example</Text>
                  </TouchableOpacity>
                </View>
              ))
            )}
          </View>
        ) : null}
      </ScrollView>

      {/* MODAL: CREATE USER / GENERATE RENTAL ID */}
      {showCreateModal ? (
        <View style={styles.modalOverlay}>
          <ScrollView contentContainerStyle={styles.modalScroll} style={{ width: '100%' }}>
            <View style={styles.modal}>
              <Text style={styles.modalTitle}>Create Account / Generate Rental ID</Text>
              <View style={styles.switchRow}>
                <TouchableOpacity style={[styles.switchPill, cIsRented && styles.switchPillActive]} onPress={() => setCIsRented(true)}>
                  <Text style={[styles.switchPillText, cIsRented && styles.switchPillTextActive]}>Generate Rental ID</Text>
                </TouchableOpacity>
                <TouchableOpacity style={[styles.switchPill, !cIsRented && styles.switchPillActive]} onPress={() => setCIsRented(false)}>
                  <Text style={[styles.switchPillText, !cIsRented && styles.switchPillTextActive]}>Standard User</Text>
                </TouchableOpacity>
              </View>

              <Text style={styles.mLabel}>Username *</Text>
              <TextInput style={styles.mInput} value={cUsername} onChangeText={setCUsername} placeholder="e.g. client_rahul" autoCapitalize="none" />

              <Text style={styles.mLabel}>Email (optional for Rental ID)</Text>
              <TextInput style={styles.mInput} value={cEmail} onChangeText={setCEmail} placeholder="auto@rented.local if blank" autoCapitalize="none" />

              <Text style={styles.mLabel}>Password (leave blank to auto-generate)</Text>
              <TextInput style={styles.mInput} value={cPassword} onChangeText={setCPassword} placeholder="Min 8 chars or leave empty" />

              <AccessPicker catalog={catalog} policy={cPolicy} extras={cExtras} allowNone={!cIsRented} hint={cIsRented ? 'A rented ID needs a policy.' : 'Without a policy the account waits for approval.'}
                onChange={(p, x) => { setCPolicy(p); setCExtras(x); }} />
              {!cIsRented ? null : (
                <>
                  <Text style={styles.mLabel}>Duration Presets</Text>
                  <View style={styles.presetRow}>
                    {DURATION_PRESETS.map((d) => (
                      <TouchableOpacity key={d} style={[styles.presetChip, cDays === String(d) && styles.presetChipActive]} onPress={() => { setCDays(String(d)); setCPlan(`Rental ${d} Days`); }}>
                        <Text style={[styles.presetChipText, cDays === String(d) && styles.presetChipTextActive]}>{d}d</Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                  <View style={styles.twoInputRow}>
                    <View style={{ flex: 1 }}>
                      <Text style={styles.mLabel}>Days</Text>
                      <TextInput style={styles.mInput} value={cDays} onChangeText={setCDays} keyboardType="numeric" />
                    </View>
                    <View style={{ flex: 1 }}>
                      <Text style={styles.mLabel}>Rent Amount (₹)</Text>
                      <TextInput style={styles.mInput} value={cAmount} onChangeText={setCAmount} keyboardType="numeric" />
                    </View>
                  </View>
                  <View style={styles.twoInputRow}>
                    <View style={{ flex: 1 }}>
                      <Text style={styles.mLabel}>Max Analyses</Text>
                      <TextInput style={styles.mInput} value={cMaxAnalyses} onChangeText={setCMaxAnalyses} placeholder="Needed for NER / translation" keyboardType="numeric" />
                    </View>
                    <View style={{ flex: 1 }}>
                      <Text style={styles.mLabel}>Max Chars</Text>
                      <TextInput style={styles.mInput} value={cMaxChars} onChangeText={setCMaxChars} placeholder="Unlimited" keyboardType="numeric" />
                    </View>
                  </View>
                  <InstallmentPlanner total={cAmount} onTotal={setCAmount} days={cDays} plan={cPay} onPlan={setCPay} />
                </>
              )}

              <View style={styles.modalBtns}>
                <TouchableOpacity style={styles.mCancel} onPress={() => setShowCreateModal(false)}>
                  <Text style={styles.mCancelText}>Cancel</Text>
                </TouchableOpacity>
                <TouchableOpacity style={styles.mConfirm} onPress={handleCreateUser} disabled={saving}>
                  <Text style={styles.mConfirmText}>{saving ? 'Creating…' : 'Create'}</Text>
                </TouchableOpacity>
              </View>
            </View>
          </ScrollView>
        </View>
      ) : null}

      {/* MODAL: RENT / RENEW EXISTING USER */}
      {rentTarget ? (
        <View style={styles.modalOverlay}>
          <ScrollView contentContainerStyle={styles.modalScroll} style={{ width: '100%' }}>
            <View style={styles.modal}>
              <Text style={styles.modalTitle}>
                {rentTarget.pending_request ? 'ID rent request' : 'Rent / Renew ID'}: @{rentTarget.username}
              </Text>
              {rentTarget.pending_request ? (() => {
                const r = rentTarget.pending_request;
                const changed = String(r.requested_days) !== rDays.trim();
                return (
                  <View style={styles.requestBox}>
                    <Text style={styles.requestBoxTitle}>@{rentTarget.username} asked for</Text>
                    <Text style={styles.requestText}>
                      <Text style={styles.bold}>{r.requested_days} days</Text>
                      {r.plan_name && r.plan_name.toLowerCase() !== `${r.requested_days} days` ? ` · ${r.plan_name}` : ''}
                      {r.offered_amount > 0 ? ` · offers ₹${r.offered_amount}` : ''}
                      {r.requested_max_analyses ? ` · ${r.requested_max_analyses} analyses` : ''}
                      {r.requested_max_chars ? ` · ${r.requested_max_chars.toLocaleString()} chars` : ''}
                    </Text>
                    {r.note ? <Text style={styles.requestText}>Note: "{r.note}"</Text> : null}
                    <Text style={styles.requestMeta}>Asked on {new Date(r.created_at).toLocaleString()}</Text>
                    {changed ? (
                      <View style={styles.requestChangedRow}>
                        <Text style={styles.requestChanged}>You are giving {rDays.trim() || '?'} days instead of {r.requested_days}.</Text>
                        <TouchableOpacity style={styles.actGhost} onPress={() => fillFromRequest(r)}>
                          <Text style={styles.actGhostText}>Use their request</Text>
                        </TouchableOpacity>
                      </View>
                    ) : (
                      <Text style={styles.requestSame}>The form below is filled with their request. Keep it or change it.</Text>
                    )}
                  </View>
                );
              })() : null}
              <View style={styles.switchRow}>
                <TouchableOpacity style={[styles.switchPill, rMode === 'extend' && styles.switchPillActive]} onPress={() => setRMode('extend')}>
                  <Text style={[styles.switchPillText, rMode === 'extend' && styles.switchPillTextActive]}>Extend Expiry</Text>
                </TouchableOpacity>
                <TouchableOpacity style={[styles.switchPill, rMode === 'set' && styles.switchPillActive]} onPress={() => setRMode('set')}>
                  <Text style={[styles.switchPillText, rMode === 'set' && styles.switchPillTextActive]}>Start Fresh From Today</Text>
                </TouchableOpacity>
              </View>

              <View style={styles.presetRow}>
                {DURATION_PRESETS.map((d) => (
                  <TouchableOpacity key={d} style={[styles.presetChip, rDays === String(d) && styles.presetChipActive]} onPress={() => { setRDays(String(d)); setRPlan(`Standard ${d} Days`); }}>
                    <Text style={[styles.presetChipText, rDays === String(d) && styles.presetChipTextActive]}>{d}d</Text>
                  </TouchableOpacity>
                ))}
              </View>

              <View style={styles.twoInputRow}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.mLabel}>Duration (Days)</Text>
                  <TextInput style={styles.mInput} value={rDays} onChangeText={setRDays} keyboardType="numeric" />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={styles.mLabel}>Rent Amount (₹)</Text>
                  <TextInput style={styles.mInput} value={rAmount} onChangeText={setRAmount} keyboardType="numeric" />
                </View>
              </View>
              <Text style={styles.mLabel}>Plan Name</Text>
              <TextInput style={styles.mInput} value={rPlan} onChangeText={setRPlan} />
              <AccessPicker catalog={catalog} policy={rPolicy} extras={rExtras} hint="A rented ID needs a policy."
                onChange={(p, x) => { setRPolicy(p); setRExtras(x); }} />
              <View style={styles.twoInputRow}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.mLabel}>Max Analyses</Text>
                  <TextInput style={styles.mInput} value={rMaxAnalyses} onChangeText={setRMaxAnalyses} placeholder="Unlimited" keyboardType="numeric" />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={styles.mLabel}>Max Chars</Text>
                  <TextInput style={styles.mInput} value={rMaxChars} onChangeText={setRMaxChars} placeholder="Unlimited" keyboardType="numeric" />
                </View>
              </View>

              <InstallmentPlanner total={rAmount} onTotal={setRAmount} days={rDays} plan={rPay} onPlan={setRPay} />
              {rMode === 'extend' && rentTarget.is_rented && rentTarget.rent_status === 'active' && !rPay.paid ? (
                <Text style={styles.requestSame}>Extension: the first payment is due when the current period ends, so the ID keeps working until then.</Text>
              ) : null}
              <View style={styles.twoInputRow}>
                <TouchableOpacity style={[styles.paidToggle, { flex: 1 }, rResetUsage ? styles.actViolet : styles.actGhost]} onPress={() => setRResetUsage(!rResetUsage)}>
                  <Text style={rResetUsage ? styles.actVioletText : styles.actGhostText}>{rResetUsage ? 'Reset Usage ✓' : 'Keep Usage'}</Text>
                </TouchableOpacity>
              </View>

              {rentTarget.pending_request ? (
                <>
                  <Text style={styles.mLabel}>Message to @{rentTarget.username} (optional)</Text>
                  <TextInput style={styles.mInput} value={rNote} onChangeText={setRNote} placeholder="Shown to the user on their request" />
                </>
              ) : null}

              <View style={styles.modalBtns}>
                <TouchableOpacity style={styles.mCancel} onPress={() => setRentTarget(null)}>
                  <Text style={styles.mCancelText}>Cancel</Text>
                </TouchableOpacity>
                {rentTarget.pending_request ? (
                  <TouchableOpacity style={[styles.actPink, { paddingVertical: 10, paddingHorizontal: 16, justifyContent: 'center' }]} onPress={rejectFromRentModal} disabled={saving}>
                    <Text style={styles.actPinkText}>Reject request</Text>
                  </TouchableOpacity>
                ) : null}
                <TouchableOpacity style={styles.mConfirm} onPress={handleSaveRent} disabled={saving}>
                  <Text style={styles.mConfirmText}>
                    {saving ? 'Saving…' : !rentTarget.pending_request ? 'Activate Rent'
                      : String(rentTarget.pending_request.requested_days) === rDays.trim() ? 'Approve as asked' : 'Approve with changes'}
                  </Text>
                </TouchableOpacity>
              </View>
            </View>
          </ScrollView>
        </View>
      ) : null}

      {/* MODAL: APPROVE / ACCESS */}
      {accessTarget ? (
        <View style={styles.modalOverlay}>
          <View style={styles.modal}>
            <Text style={styles.modalTitle}>
              {accessTarget.access_state === 'pending' ? 'Approve' : 'Access of'} @{accessTarget.username}
            </Text>
              <AccessPicker catalog={catalog} policy={aPolicy} extras={aExtras} allowNone
                onChange={(p, x) => { setAPolicy(p); setAExtras(x); }} />
            <View style={styles.modalBtns}>
              <TouchableOpacity style={styles.mCancel} onPress={() => setAccessTarget(null)}>
                <Text style={styles.mCancelText}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.mConfirm} onPress={handleSaveAccess} disabled={saving}>
                <Text style={styles.mConfirmText}>{saving ? 'Saving…' : 'Save access'}</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      ) : null}

      {/* MODAL: EDIT USER */}
      {editTarget ? (
        <View style={styles.modalOverlay}>
          <View style={styles.modal}>
            <Text style={styles.modalTitle}>Edit Account: @{editTarget.username}</Text>
            <Text style={styles.mLabel}>Email</Text>
            <TextInput style={styles.mInput} value={eEmail} onChangeText={setEEmail} autoCapitalize="none" />
            <Text style={styles.mLabel}>Reset Password (optional)</Text>
            <TextInput style={styles.mInput} value={eNewPassword} onChangeText={setENewPassword} placeholder="Leave blank to keep existing" />
            <View style={styles.switchRow}>
              <TouchableOpacity style={[styles.switchPill, eActive && styles.actGreen]} onPress={() => setEActive(!eActive)}>
                <Text style={eActive ? styles.actGreenText : styles.actPinkText}>{eActive ? 'Active' : 'Disabled'}</Text>
              </TouchableOpacity>
            </View>
            <View style={styles.modalBtns}>
              <TouchableOpacity style={styles.mCancel} onPress={() => setEditTarget(null)}>
                <Text style={styles.mCancelText}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.mConfirm} onPress={handleSaveEditUser} disabled={saving}>
                <Text style={styles.mConfirmText}>{saving ? 'Saving…' : 'Save'}</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      ) : null}

      {/* MODAL: DECIDE RENT REQUEST */}
      {decideTarget ? (
        <View style={styles.modalOverlay}>
          <ScrollView contentContainerStyle={styles.modalScroll} style={{ width: '100%' }}>
          <View style={styles.modal}>
            <Text style={styles.modalTitle}>
              {dDecision === 'approved' ? 'Approve' : 'Reject'} Request #{decideTarget.id} (@{decideTarget.username})
            </Text>
            {dDecision === 'approved' ? (
              <>
              <AccessPicker catalog={catalog} policy={dPolicy} extras={dExtras}
                hint="Nothing chosen: the account keeps its current policy. A new account needs one."
                onChange={(p, x) => { setDPolicy(p); setDExtras(x); }} />
                <View style={styles.twoInputRow}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.mLabel}>Days</Text>
                    <TextInput style={styles.mInput} value={dDays} onChangeText={setDDays} keyboardType="numeric" />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.mLabel}>Amount (₹)</Text>
                    <TextInput style={styles.mInput} value={dAmount} onChangeText={setDAmount} keyboardType="numeric" />
                  </View>
                </View>
                <View style={styles.twoInputRow}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.mLabel}>Max Analyses</Text>
                    <TextInput style={styles.mInput} value={dMaxAnalyses} onChangeText={setDMaxAnalyses} placeholder="Unlimited" keyboardType="numeric" />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.mLabel}>Max Chars</Text>
                    <TextInput style={styles.mInput} value={dMaxChars} onChangeText={setDMaxChars} placeholder="Unlimited" keyboardType="numeric" />
                  </View>
                </View>
                <InstallmentPlanner total={dAmount} onTotal={setDAmount} days={dDays} plan={dPay} onPlan={setDPay} />
              </>
            ) : null}
            <Text style={styles.mLabel}>Admin Note (optional)</Text>
            <TextInput style={styles.mInput} value={dNote} onChangeText={setDNote} placeholder="Reply visible to user…" />
            <View style={styles.modalBtns}>
              <TouchableOpacity style={styles.mCancel} onPress={() => setDecideTarget(null)}>
                <Text style={styles.mCancelText}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={[styles.mConfirm, dDecision === 'rejected' && { backgroundColor: '#ec4899' }]}
                onPress={handleDecideSubmit}
                disabled={saving}
              >
                <Text style={styles.mConfirmText}>{saving ? 'Saving…' : dDecision === 'approved' ? 'Approve & Activate' : 'Confirm Reject'}</Text>
              </TouchableOpacity>
            </View>
          </View>
          </ScrollView>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: '#F3F2FF' },
  container: { padding: 18, paddingBottom: 50 },
  toast: { padding: 12, borderRadius: 12, marginBottom: 12, alignItems: 'center' },
  toastText: { color: '#fff', fontWeight: '700', fontSize: 13 },

  credsBanner: {
    flexDirection: 'row', alignItems: 'center', backgroundColor: '#EDE9FE',
    borderWidth: 1.5, borderColor: '#7c3aed', borderRadius: 14, padding: 14, marginBottom: 14,
  },
  credsTitle: { fontSize: 13, fontWeight: '800', color: '#4c1d95' },
  credsText: { fontSize: 13, color: '#1e1b4b', marginTop: 4, fontWeight: '600' },
  credsCopyBtn: { backgroundColor: '#7c3aed', paddingHorizontal: 12, paddingVertical: 7, borderRadius: 8 },
  credsCopyText: { color: '#fff', fontWeight: '700', fontSize: 12 },

  kpiGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 12, marginBottom: 16 },
  kpiCard: {
    flex: 1, minWidth: 160, backgroundColor: '#fff', borderRadius: 16, padding: 14,
    borderWidth: 1, borderColor: '#EDE9FE',
    shadowColor: '#7c3aed', shadowOffset: { width: 0, height: 3 }, shadowOpacity: 0.06, shadowRadius: 10,
  },
  kpiLabel: { fontSize: 10, fontWeight: '800', color: '#8b7bb8', textTransform: 'uppercase', letterSpacing: 0.8 },
  kpiValue: { fontSize: 22, fontWeight: '900', color: '#1e1b4b', marginTop: 4 },
  kpiSub: { fontSize: 11, color: '#6b5f8d', marginTop: 3 },

  tabRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 14, alignItems: 'center' },
  tabBtn: {
    paddingHorizontal: 14, paddingVertical: 8, borderRadius: 20,
    backgroundColor: '#fff', borderWidth: 1.5, borderColor: '#EDE9FE',
  },
  tabBtnActive: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  tabBtnText: { fontSize: 13, fontWeight: '700', color: '#6b5f8d' },
  tabBtnTextActive: { color: '#fff' },
  refreshBtn: {
    marginLeft: 'auto' as any, paddingHorizontal: 14, paddingVertical: 8,
    borderRadius: 20, backgroundColor: '#fff', borderWidth: 1.5, borderColor: '#EDE9FE',
  },
  refreshBtnText: { fontSize: 12, fontWeight: '700', color: '#7c3aed' },

  toolbar: { flexDirection: 'row', flexWrap: 'wrap', gap: 10, marginBottom: 10 },
  searchInput: {
    flex: 1, minWidth: 200, backgroundColor: '#fff', borderRadius: 12, paddingHorizontal: 14,
    paddingVertical: 10, borderWidth: 1.5, borderColor: '#EDE9FE', fontSize: 14, color: '#1e1b4b',
  },
  generateBtn: {
    backgroundColor: '#7c3aed', borderRadius: 12, paddingHorizontal: 16, paddingVertical: 11,
    justifyContent: 'center', shadowColor: '#7c3aed', shadowOffset: { width: 0, height: 4 }, shadowOpacity: 0.25, shadowRadius: 8,
  },
  generateBtnText: { color: '#fff', fontWeight: '800', fontSize: 13 },

  filterRow: { flexDirection: 'row', gap: 6, flexWrap: 'wrap' },
  filterPill: {
    paddingHorizontal: 12, paddingVertical: 6, borderRadius: 18,
    backgroundColor: '#fff', borderWidth: 1, borderColor: '#EDE9FE',
  },
  filterPillActive: { backgroundColor: '#EDE9FE', borderColor: '#7c3aed' },
  filterPillText: { fontSize: 12, fontWeight: '600', color: '#6b5f8d' },
  filterPillTextActive: { color: '#6d28d9', fontWeight: '800' },

  card: {
    backgroundColor: '#fff', borderRadius: 16, padding: 15, marginBottom: 12,
    borderWidth: 1, borderColor: '#EDE9FE',
    shadowColor: '#7c3aed', shadowOffset: { width: 0, height: 2 }, shadowOpacity: 0.05, shadowRadius: 10,
  },
  logCard: {
    backgroundColor: '#fff', borderRadius: 14, padding: 12, marginBottom: 8,
    borderWidth: 1, borderColor: '#EDE9FE',
  },
  cardTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  userTitleRow: { flexDirection: 'row', alignItems: 'center', gap: 12, flex: 1 },
  avatar: {
    width: 40, height: 40, borderRadius: 12, backgroundColor: '#EDE9FE',
    justifyContent: 'center', alignItems: 'center',
  },
  avatarText: { color: '#6d28d9', fontWeight: '900', fontSize: 13 },
  badgeRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 6 },
  username: { fontSize: 15, fontWeight: '800', color: '#1e1b4b' },
  email: { fontSize: 12, color: '#6b5f8d', marginTop: 3 },
  logDate: { fontSize: 11, color: '#a78bfa', marginLeft: 'auto' as any },
  noteLine: { fontSize: 13, color: '#1e1b4b', marginTop: 6 },

  badge: { paddingHorizontal: 8, paddingVertical: 3, borderRadius: 12, borderWidth: 1 },
  badgeAdmin: { backgroundColor: '#EDE9FE', borderColor: '#7c3aed' },
  badgeUser: { backgroundColor: '#F8F7FF', borderColor: '#EDE9FE' },
  badgeGreen: { backgroundColor: '#f0fdf4', borderColor: '#86efac' },
  badgePink: { backgroundColor: '#fdf2f8', borderColor: '#fbcfe8' },
  badgeAmber: { backgroundColor: '#fffbeb', borderColor: '#fde68a' },
  badgeViolet: { backgroundColor: '#EDE9FE', borderColor: '#c4b5fd' },
  badgeText: { fontSize: 10, fontWeight: '800' },
  textAdmin: { color: '#6d28d9' },
  textUser: { color: '#6b5f8d' },
  textGreen: { color: '#16a34a' },
  textPink: { color: '#ec4899' },
  textAmber: { color: '#b45309' },
  textViolet: { color: '#7c3aed' },

  rentInfoBar: {
    marginTop: 10, backgroundColor: '#F8F7FF', borderRadius: 10, padding: 10,
    borderWidth: 1, borderColor: '#EDE9FE', gap: 3,
  },
  rentInfoText: { fontSize: 12, color: '#4c1d95' },
  requestBar: {
    marginTop: 10, backgroundColor: '#FFFBEB', borderRadius: 10, padding: 10,
    borderWidth: 1, borderColor: '#FDE68A',
  },
  requestBox: {
    marginTop: 4, marginBottom: 8, backgroundColor: '#FFFBEB', borderRadius: 12, padding: 12,
    borderWidth: 1, borderColor: '#FDE68A', gap: 4,
  },
  requestBoxTitle: { fontSize: 11, fontWeight: '800', color: '#b45309', textTransform: 'uppercase' },
  requestText: { fontSize: 13, color: '#78350f' },
  requestMeta: { fontSize: 11, color: '#a16207' },
  requestSame: { fontSize: 12, color: '#15803d', marginTop: 4 },
  requestChangedRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginTop: 4 },
  requestChanged: { fontSize: 12, fontWeight: '700', color: '#b45309' },
  bold: { fontWeight: '800' },

  actionRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 12 },
  actViolet: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 9, backgroundColor: '#7c3aed' },
  actVioletText: { color: '#fff', fontWeight: '700', fontSize: 12 },
  actGreen: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 9, backgroundColor: '#f0fdf4', borderWidth: 1, borderColor: '#86efac' },
  actGreenText: { color: '#16a34a', fontWeight: '700', fontSize: 12 },
  actAmber: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 9, backgroundColor: '#fffbeb', borderWidth: 1, borderColor: '#fde68a' },
  actAmberText: { color: '#b45309', fontWeight: '700', fontSize: 12 },
  actPink: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 9, backgroundColor: '#fdf2f8', borderWidth: 1, borderColor: '#fbcfe8' },
  actPinkText: { color: '#ec4899', fontWeight: '700', fontSize: 12 },
  actGhost: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 9, backgroundColor: '#F8F7FF', borderWidth: 1, borderColor: '#EDE9FE' },
  actGhostText: { color: '#6d28d9', fontWeight: '700', fontSize: 12 },

  emptyBox: { padding: 40, alignItems: 'center' },
  emptyText: { color: '#a78bfa', fontSize: 14, fontWeight: '600' },

  modalOverlay: {
    position: 'absolute', top: 0, left: 0, right: 0, bottom: 0,
    backgroundColor: 'rgba(30,27,75,0.55)', justifyContent: 'center', alignItems: 'center', zIndex: 9999, padding: 16,
  },
  modalScroll: { maxHeight: '92%' as any },
  modal: {
    backgroundColor: '#fff', borderRadius: 20, padding: 20, width: '100%', maxWidth: 480, alignSelf: 'center',
    borderWidth: 1, borderColor: '#EDE9FE',
    shadowColor: '#7c3aed', shadowOffset: { width: 0, height: 12 }, shadowOpacity: 0.22, shadowRadius: 24,
  },
  modalTitle: { fontSize: 17, fontWeight: '800', color: '#1e1b4b', marginBottom: 12 },
  mLabel: { fontSize: 11, fontWeight: '700', color: '#6d28d9', marginTop: 10, marginBottom: 4, textTransform: 'uppercase' },
  mInput: {
    borderWidth: 1.5, borderColor: '#EDE9FE', borderRadius: 10, padding: 10,
    fontSize: 13, color: '#1e1b4b', backgroundColor: '#F8F7FF',
  },
  twoInputRow: { flexDirection: 'row', gap: 10 },
  switchRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 8, marginBottom: 4 },
  switchPill: {
    paddingHorizontal: 12, paddingVertical: 7, borderRadius: 18,
    backgroundColor: '#F8F7FF', borderWidth: 1.5, borderColor: '#EDE9FE',
  },
  switchPillActive: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  switchPillText: { fontSize: 12, fontWeight: '700', color: '#6b5f8d' },
  switchPillTextActive: { color: '#fff' },
  presetRow: { flexDirection: 'row', gap: 8, marginTop: 6 },
  presetChip: {
    paddingHorizontal: 12, paddingVertical: 6, borderRadius: 16,
    backgroundColor: '#F8F7FF', borderWidth: 1, borderColor: '#EDE9FE',
  },
  presetChipActive: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  presetChipText: { fontSize: 12, fontWeight: '700', color: '#6b5f8d' },
  presetChipTextActive: { color: '#fff' },
  paidToggle: { marginTop: 12, alignItems: 'center', paddingVertical: 9, borderRadius: 10 },
  modalBtns: { flexDirection: 'row', justifyContent: 'flex-end', gap: 10, marginTop: 16 },
  mCancel: {
    paddingHorizontal: 16, paddingVertical: 10, borderRadius: 10,
    backgroundColor: '#F3F2FF', borderWidth: 1, borderColor: '#EDE9FE',
  },
  mCancelText: { color: '#6b5f8d', fontWeight: '700' },
  mConfirm: { paddingHorizontal: 18, paddingVertical: 10, borderRadius: 10, backgroundColor: '#7c3aed' },
  mConfirmText: { color: '#fff', fontWeight: '800' },
});
