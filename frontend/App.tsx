import React, { useState, useMemo, useRef, useEffect } from 'react';
import {
  View, Text, TouchableOpacity, StyleSheet,
  SafeAreaView, Platform, useWindowDimensions, ActivityIndicator,
  Animated,
} from 'react-native';
import { AuthProvider, useAuth } from './src/context/AuthContext';
import HomeScreen from './src/screens/HomeScreen';
import HistoryScreen from './src/screens/HistoryScreen';
import ReviewScreen from './src/screens/ReviewScreen';
import RentalScreen from './src/screens/RentalScreen';
import SharedScreen from './src/screens/SharedScreen';
import TasksScreen from './src/screens/TasksScreen';
import AdminScreen from './src/screens/AdminScreen';
import LoginScreen from './src/screens/LoginScreen';
import RegisterScreen from './src/screens/RegisterScreen';

type Tab = 'annotate' | 'history' | 'review' | 'tasks' | 'shared' | 'rent' | 'admin';

const SIDEBAR_W = 230;
const SIDEBAR_COLLAPSED = 0;

// ── Inner app (wrapped by AuthProvider) ────────────────────────────────────
function AppInner() {
  const { token, user, logout, can, isLoading } = useAuth();
  const [activeTab, setActiveTab] = useState<Tab>('annotate');
  const [showRegister, setShowRegister] = useState(false);
  const { width } = useWindowDimensions();
  const canSidebar = Platform.OS === 'web' && width >= 768;
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const sidebarAnim = useRef(new Animated.Value(SIDEBAR_W)).current;
  const isAdmin = user?.role === 'admin';                     // the owner (the one admin)
  const isCoadmin = !isAdmin && !!user?.portal_admin;        // given the admin portal by the owner

  useEffect(() => {
    Animated.timing(sidebarAnim, {
      toValue: sidebarOpen ? SIDEBAR_W : SIDEBAR_COLLAPSED,
      duration: 240,
      useNativeDriver: false,
    }).start();
  }, [sidebarOpen]);

  const toggleSidebar = () => setSidebarOpen((v) => !v);

  const navItems = useMemo(() => {
    // Only what this account may use; "My Access" is always there
    const base: { key: Tab; label: string; letter: string }[] = [];
    if (can('ner.run') || can('translate.run')) base.push({ key: 'annotate', label: 'Annotate', letter: 'A' });
    if (can('annotations.view')) base.push({ key: 'history', label: 'History', letter: 'H' });
    if (can('annotations.edit')) base.push({ key: 'review', label: 'Review', letter: 'R' });
    // the admin gets no tasks and no shared files (the Admin Panel shows them all), so these pages would always be empty
    if (can('tasks.work') && !isAdmin) base.push({ key: 'tasks', label: 'My Tasks', letter: 'T' });
    if (can('shared.view') && !isAdmin) base.push({ key: 'shared', label: 'Shared with me', letter: 'S' });
    base.push({ key: 'rent', label: 'My Access', letter: 'M' });
    if (isAdmin || isCoadmin) {
      base.push({ key: 'admin', label: 'Admin Panel', letter: 'P' });
    }
    return base;
  }, [isAdmin, isCoadmin, can]);

  const currentTab: Tab = navItems.some((item) => item.key === activeTab) ? activeTab : navItems[0].key;

  // Loading state while AsyncStorage hydrates
  if (isLoading) {
    return (
      <View style={styles.loadingContainer}>
        <View style={styles.logoBox}>
          <Text style={styles.logoText}>LAT</Text>
        </View>
        <ActivityIndicator size="large" color="#7c3aed" style={{ marginTop: 24 }} />
        <Text style={styles.loadingText}>Loading…</Text>
      </View>
    );
  }

  // Not logged in → show Login or Register
  if (!token) {
    if (showRegister) {
      return <RegisterScreen onSwitchToLogin={() => setShowRegister(false)} />;
    }
    return <LoginScreen onSwitchToRegister={() => setShowRegister(true)} />;
  }

  const pageTitles: Record<Tab, { title: string; sub: string }> = {
    annotate: { title: 'Annotate & Translate', sub: 'Upload documents or paste text, detect entities, translate and verify output' },
    history:  { title: 'Annotation History', sub: 'Browse, search and export your saved annotations' },
    review:   { title: 'Human Verification Queue', sub: 'Review, edit and approve or reject saved annotations' },
    tasks:    { title: 'My Tasks', sub: 'Work the administrator gave you' },
    shared:   { title: 'Shared with me', sub: 'Files and work the administrator shared with you' },
    rent:     { title: 'My Access & ID Rent', sub: 'See what your account can do, your rental limits, and request a rental or renewal' },
    admin:    { title: 'Admin Panel', sub: 'Manage user accounts, generate rental IDs, approve requests and view logs' },
  };

  // Logged in → show main app
  return (
    <SafeAreaView style={styles.root}>

      {/* TOP HEADER — glass effect */}
      <View style={[styles.header, !canSidebar && styles.headerSmall]}>
        <View style={styles.headerLeft}>
          {/* Sidebar toggle */}
          {canSidebar && (
            <TouchableOpacity style={styles.toggleBtn} onPress={toggleSidebar} activeOpacity={0.7}>
              <View style={styles.hamburger}>
                <View style={styles.hamburgerLine} />
                <View style={[styles.hamburgerLine, { width: sidebarOpen ? 18 : 14 }]} />
                <View style={styles.hamburgerLine} />
              </View>
            </TouchableOpacity>
          )}
          <View style={styles.logoBox}>
            <Text style={styles.logoText}>LAT</Text>
          </View>
          {canSidebar ? (
            <View>
              <Text style={styles.headerTitle}>Language Annotation Tool</Text>
              <Text style={styles.headerSub}>NER  ·  Translation  ·  Verification  ·  Export</Text>
            </View>
          ) : null}
        </View>

        <View style={styles.headerRight}>
          {/* User info + role/rent badge + logout */}
          <View style={styles.userArea}>
            <View style={styles.userChip}>
              <Text style={styles.userGreeting} numberOfLines={1}>@{user?.username}</Text>
              {isAdmin || isCoadmin ? (
                <View style={styles.adminBadge}>
                  <Text style={styles.adminBadgeText}>{isAdmin ? 'ADMIN' : 'CO-ADMIN'}</Text>
                </View>
              ) : user?.is_rented ? (
                <View style={styles.rentedBadge}>
                  <Text style={styles.rentedBadgeText}>
                    {user.rent_days_left !== null && user.rent_days_left !== undefined ? `${user.rent_days_left}d` : 'RENTED'}
                  </Text>
                </View>
              ) : null}
            </View>
            <TouchableOpacity style={styles.logoutBtn} onPress={logout}>
              <Text style={styles.logoutBtnText}>Logout</Text>
            </TouchableOpacity>
          </View>
        </View>
      </View>

      {/* Menu on small screens: on its own line below the header, so that every tab and Logout stay on the screen */}
      {!canSidebar && (
        <View style={styles.smallMenu}>
          {navItems.map((item) => (
            <TouchableOpacity
              key={item.key}
              style={[styles.headerTab, currentTab === item.key && styles.headerTabActive]}
              onPress={() => setActiveTab(item.key)}
            >
              <Text style={[styles.headerTabText, currentTab === item.key && styles.headerTabTextActive]}>
                {item.label}
              </Text>
            </TouchableOpacity>
          ))}
        </View>
      )}

      {/* ACCESS STATE BANNER (waiting for approval, expired, suspended, revoked) */}
      {user?.access_message ? (
        <View style={styles.warningStrip}>
          <Text style={styles.warningStripText}>
            {isCoadmin && user.access_state === 'pending'
              ? 'You can use the Admin Panel. Annotate, History and the other features need an access policy from the owner.'
              : user.access_message}
          </Text>
          <TouchableOpacity style={styles.warningStripBtn} onPress={() => setActiveTab('rent')}>
            <Text style={styles.warningStripBtnText}>{user.access_state === 'unpaid' ? 'Pay now' : 'My Access'}</Text>
          </TouchableOpacity>
        </View>
      ) : null}

      {/* EXPIRY / QUOTA WARNING BANNER */}
      {user?.rent_warning ? (
        <View style={styles.warningStrip}>
          <Text style={styles.warningStripText}>{user.rent_warning}</Text>
          <TouchableOpacity style={styles.warningStripBtn} onPress={() => setActiveTab('rent')}>
            <Text style={styles.warningStripBtnText}>{user.rent_next_payment ? 'Pay / View Plan' : 'Renew / View Plan'}</Text>
          </TouchableOpacity>
        </View>
      ) : null}

      {/* BODY: sidebar + content */}
      <View style={styles.body}>

        {/* SIDEBAR — animated, glass effect */}
        {canSidebar && (
          <Animated.View style={[styles.sidebar, { width: sidebarAnim }]}>
            <Animated.View style={[styles.sidebarInner, {
              opacity: sidebarAnim.interpolate({ inputRange: [0, SIDEBAR_W * 0.4, SIDEBAR_W], outputRange: [0, 0, 1] }),
            }]}>
              <Text style={styles.sidebarSection}>WORKSPACE</Text>
              {navItems.map((item) => (
                <TouchableOpacity
                  key={item.key}
                  style={[styles.navItem, currentTab === item.key && styles.navItemActive]}
                  onPress={() => setActiveTab(item.key)}
                  activeOpacity={0.7}
                >
                  <View style={[styles.navIcon, currentTab === item.key && styles.navIconActive]}>
                    <Text style={[styles.navIconText, currentTab === item.key && styles.navIconTextActive]}>
                      {item.letter}
                    </Text>
                  </View>
                  <Text style={[styles.navLabel, currentTab === item.key && styles.navLabelActive]}>
                    {item.label}
                  </Text>
                </TouchableOpacity>
              ))}

              {/* Sidebar footer */}
              <View style={styles.sidebarFooter}>
                <View style={[styles.statusDot, user?.is_rented && (user?.rent_days_left ?? 99) <= 3 && { backgroundColor: '#f59e0b' }]} />
                <View style={{ flex: 1 }}>
                  <Text style={styles.sidebarFooterText} numberOfLines={1}>
                    {user?.username || 'Connected'}
                  </Text>
                  <Text style={styles.sidebarFooterSub} numberOfLines={1}>
                    {isAdmin ? 'Administrator' : isCoadmin ? 'Co-admin'
                      : user?.access_state !== 'active' ? (user?.access_state || 'pending').toUpperCase()
                      : user?.is_rented ? `Rented · ${user.rent_days_left ?? 0}d left`
                      : user?.access_policy_label || 'Standard Account'}
                  </Text>
                </View>
              </View>
            </Animated.View>
          </Animated.View>
        )}

        {/* MAIN CONTENT */}
        <View style={styles.content}>
          {/* Page title bar — glass effect */}
          <View style={styles.pageTitleBar}>
            <Text style={styles.pageTitle}>{pageTitles[currentTab].title}</Text>
            <Text style={styles.pageSubtitle}>{pageTitles[currentTab].sub}</Text>
          </View>

          {currentTab === 'annotate' ? <HomeScreen /> :
           currentTab === 'history'  ? <HistoryScreen /> :
           currentTab === 'review'   ? <ReviewScreen /> :
           currentTab === 'tasks'    ? <TasksScreen /> :
           currentTab === 'shared'   ? <SharedScreen /> :
           currentTab === 'rent'     ? <RentalScreen /> :
           <AdminScreen />}
        </View>
      </View>
    </SafeAreaView>
  );
}

// ── Root export (wraps with AuthProvider) ──────────────────────────────────
export default function App() {
  return (
    <AuthProvider>
      <AppInner />
    </AuthProvider>
  );
}

const styles = StyleSheet.create({
  // Loading
  loadingContainer: {
    flex: 1,
    backgroundColor: '#F8F7FF',
    justifyContent: 'center',
    alignItems: 'center',
  },
  loadingText: {
    color: '#7c3aed',
    marginTop: 12,
    fontSize: 14,
    fontWeight: '600',
  },

  root: {
    flex: 1,
    backgroundColor: '#EEEDF8',
  },

  // ── HEADER (glass)
  header: {
    backgroundColor: 'rgba(255,255,255,0.72)',
    ...(Platform.OS === 'web' ? { backdropFilter: 'blur(18px)', WebkitBackdropFilter: 'blur(18px)' } as any : {}),
    paddingVertical: 0,
    paddingHorizontal: 24,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    height: 64,
    borderBottomWidth: 1,
    borderBottomColor: 'rgba(124,58,237,0.08)',
    shadowColor: '#7c3aed',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.06,
    shadowRadius: 12,
    zIndex: 100,
  },
  headerLeft: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  headerRight: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    flexShrink: 1,          // a long username gets shorter, so that Logout stays on the screen
  },

  // Hamburger toggle
  toggleBtn: {
    width: 36,
    height: 36,
    borderRadius: 10,
    backgroundColor: 'rgba(124,58,237,0.07)',
    justifyContent: 'center',
    alignItems: 'center',
  },
  hamburger: {
    gap: 4,
    alignItems: 'center',
  },
  hamburgerLine: {
    width: 18,
    height: 2,
    borderRadius: 2,
    backgroundColor: '#7c3aed',
  },

  logoBox: {
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: '#7c3aed',
    justifyContent: 'center',
    alignItems: 'center',
    shadowColor: '#7c3aed',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.3,
    shadowRadius: 8,
  },
  logoText: {
    color: '#fff',
    fontWeight: '900',
    fontSize: 14,
    letterSpacing: 0.5,
  },
  headerTitle: {
    color: '#1e1b4b',
    fontSize: 16,
    fontWeight: '800',
    letterSpacing: 0.2,
  },
  headerSub: {
    color: '#8b7bb8',
    fontSize: 11,
    marginTop: 1,
    fontWeight: '500',
  },
  headerSmall: {
    paddingHorizontal: 12,
  },
  smallMenu: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 4,
    paddingHorizontal: 8,
    paddingVertical: 6,
    backgroundColor: 'rgba(255,255,255,0.72)',
    borderBottomWidth: 1,
    borderBottomColor: 'rgba(124,58,237,0.08)',
  },
  headerTab: {
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 20,
  },
  headerTabActive: {
    backgroundColor: '#7c3aed',
  },
  headerTabText: {
    color: '#8b7bb8',
    fontWeight: '600',
    fontSize: 12,
  },
  headerTabTextActive: {
    color: '#fff',
  },
  userArea: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginLeft: 8,
    flexShrink: 1,
  },
  userChip: {
    flexShrink: 1,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: 'rgba(124,58,237,0.06)',
    ...(Platform.OS === 'web' ? { backdropFilter: 'blur(8px)' } as any : {}),
    paddingHorizontal: 14,
    paddingVertical: 7,
    borderRadius: 22,
    borderWidth: 1,
    borderColor: 'rgba(124,58,237,0.1)',
  },
  userGreeting: {
    flexShrink: 1,
    color: '#6d28d9',
    fontSize: 13,
    fontWeight: '700',
  },
  adminBadge: {
    backgroundColor: '#7c3aed',
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 10,
  },
  adminBadgeText: {
    color: '#fff',
    fontSize: 9,
    fontWeight: '800',
    letterSpacing: 0.5,
  },
  rentedBadge: {
    backgroundColor: '#EDE9FE',
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 10,
  },
  rentedBadgeText: {
    color: '#6d28d9',
    fontSize: 10,
    fontWeight: '800',
  },
  logoutBtn: {
    backgroundColor: 'rgba(236,72,153,0.08)',
    paddingHorizontal: 14,
    paddingVertical: 7,
    borderRadius: 22,
    borderWidth: 1,
    borderColor: 'rgba(236,72,153,0.15)',
  },
  logoutBtnText: {
    color: '#ec4899',
    fontSize: 12,
    fontWeight: '700',
  },

  warningStrip: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: '#fffbeb',
    borderBottomWidth: 1,
    borderBottomColor: '#fde68a',
    paddingHorizontal: 24,
    paddingVertical: 8,
    gap: 12,
    flexWrap: 'wrap',
  },
  warningStripText: {
    color: '#92400e',
    fontSize: 13,
    fontWeight: '700',
    flex: 1,
  },
  warningStripBtn: {
    backgroundColor: '#f59e0b',
    paddingHorizontal: 12,
    paddingVertical: 5,
    borderRadius: 16,
  },
  warningStripBtnText: {
    color: '#fff',
    fontSize: 12,
    fontWeight: '800',
  },

  // ── BODY
  body: {
    flex: 1,
    flexDirection: 'row',
  },

  // ── SIDEBAR (glass, animated)
  sidebar: {
    overflow: 'hidden',
    backgroundColor: 'rgba(255,255,255,0.55)',
    ...(Platform.OS === 'web' ? { backdropFilter: 'blur(20px)', WebkitBackdropFilter: 'blur(20px)' } as any : {}),
    borderRightWidth: 1,
    borderRightColor: 'rgba(124,58,237,0.08)',
    shadowColor: '#7c3aed',
    shadowOffset: { width: 2, height: 0 },
    shadowOpacity: 0.04,
    shadowRadius: 10,
  },
  sidebarInner: {
    width: SIDEBAR_W,
    paddingTop: 24,
    paddingHorizontal: 14,
    flex: 1,
  },
  sidebarSection: {
    fontSize: 10,
    fontWeight: '800',
    color: '#a78bfa',
    letterSpacing: 1.8,
    marginBottom: 16,
    paddingLeft: 10,
  },
  navItem: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingVertical: 11,
    paddingHorizontal: 12,
    borderRadius: 12,
    marginBottom: 4,
  },
  navItemActive: {
    backgroundColor: 'rgba(124,58,237,0.1)',
    ...(Platform.OS === 'web' ? { backdropFilter: 'blur(6px)' } as any : {}),
  },
  navIcon: {
    width: 32,
    height: 32,
    borderRadius: 10,
    backgroundColor: 'rgba(243,242,255,0.8)',
    justifyContent: 'center',
    alignItems: 'center',
  },
  navIconActive: {
    backgroundColor: '#7c3aed',
    shadowColor: '#7c3aed',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.35,
    shadowRadius: 6,
  },
  navIconText: {
    color: '#8b7bb8',
    fontWeight: '700',
    fontSize: 13,
  },
  navIconTextActive: {
    color: '#fff',
  },
  navLabel: {
    color: '#6b5f8d',
    fontSize: 14,
    fontWeight: '600',
  },
  navLabelActive: {
    color: '#6d28d9',
    fontWeight: '800',
  },
  sidebarFooter: {
    position: 'absolute',
    bottom: 20,
    left: 14,
    right: 14,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    backgroundColor: 'rgba(255,255,255,0.65)',
    ...(Platform.OS === 'web' ? { backdropFilter: 'blur(10px)' } as any : {}),
    borderRadius: 14,
    paddingVertical: 10,
    paddingHorizontal: 12,
    borderWidth: 1,
    borderColor: 'rgba(124,58,237,0.08)',
  },
  statusDot: {
    width: 9,
    height: 9,
    borderRadius: 5,
    backgroundColor: '#10b981',
  },
  sidebarFooterText: {
    color: '#1e1b4b',
    fontSize: 12,
    fontWeight: '700',
  },
  sidebarFooterSub: {
    color: '#8b7bb8',
    fontSize: 10,
    fontWeight: '600',
  },

  // ── CONTENT
  content: {
    flex: 1,
    backgroundColor: '#EEEDF8',
  },
  pageTitleBar: {
    paddingHorizontal: 28,
    paddingTop: 20,
    paddingBottom: 16,
    backgroundColor: 'rgba(255,255,255,0.45)',
    ...(Platform.OS === 'web' ? { backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)' } as any : {}),
    borderBottomWidth: 1,
    borderBottomColor: 'rgba(124,58,237,0.06)',
  },
  pageTitle: {
    fontSize: 22,
    fontWeight: '800',
    color: '#1e1b4b',
    letterSpacing: 0.1,
  },
  pageSubtitle: {
    fontSize: 13,
    color: '#8b7bb8',
    marginTop: 3,
    fontWeight: '500',
  },
});
