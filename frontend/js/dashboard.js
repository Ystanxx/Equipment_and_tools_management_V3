// ===== Navigation and overview =====
// Global unread notification count cache
let _unreadNotificationCount = 0;
let _menuBadgeState = {
  managedAssets: 0,
  borrowApprovals: 0,
  returnApprovals: 0,
  userMgmt: 0,
};


async function refreshUnreadCount() {
  await ensureNavigationState(Api.getUser(), true);
}

function buildMenuBadge(key, count) {
  if (count == null) return `<span data-menu-badge="${key}" title="计数暂不可用" aria-label="计数暂不可用">?</span>`;
  if (count <= 0) return '';
  return `<span class="chip chip--danger" data-menu-badge="${key}" style="margin-left:6px;font-size:11px;min-width:18px;text-align:center;">${count > 99 ? '99+' : count}</span>`;
}

function getManagedAssetsSeenKey(user) {
  return user ? `managed_assets_seen_at:${user.id}` : '';
}

function getManagedAssetsSeenAt(user) {
  if (!user) return '';
  return localStorage.getItem(getManagedAssetsSeenKey(user)) || '';
}

function markManagedAssetsSeen() {
  const user = Api.getUser();
  if (!user || (user.role !== 'ASSET_ADMIN' && user.role !== 'SUPER_ADMIN')) return;
  localStorage.setItem(getManagedAssetsSeenKey(user), new Date().toISOString());
  _menuBadgeState.managedAssets = 0;
  document.querySelectorAll('[data-menu-badge="managed-assets"]').forEach((el) => el.remove());
}

let _dashboardSummary = null;
let _navigationError = false;

let _navigationRequest = null;
let _navigationLoadedAt = 0;
let _navigationUserId = '';
let _navigationToken = '';
function updateNavigationBadges() {
  const counts = {dashboard: _menuBadgeState.borrowApprovals == null || _menuBadgeState.returnApprovals == null ? null : _menuBadgeState.borrowApprovals + _menuBadgeState.returnApprovals, 'managed-assets': _menuBadgeState.managedAssets, 'borrow-approvals': _menuBadgeState.borrowApprovals,
    'return-approvals': _menuBadgeState.returnApprovals, 'user-mgmt': _menuBadgeState.userMgmt, notifications: _unreadNotificationCount};
  Object.entries(counts).forEach(([route, count]) => {
    document.querySelectorAll(`a[data-nav="${route}"]`).forEach(link => {
      link.querySelectorAll('[data-menu-badge]').forEach(badge => badge.remove());
      if (count == null || count > 0) link.insertAdjacentHTML('beforeend', buildMenuBadge(route, count));
    });
  });
}
async function ensureNavigationState(user = Api.getUser(), force = false) {
  if (!Api.getToken() || !user) {
    _unreadNotificationCount = 0;
    _menuBadgeState = { managedAssets: 0, borrowApprovals: 0, returnApprovals: 0, userMgmt: 0 };
    return;
  }
  const token = Api.getToken();
  const sameSession = _navigationUserId === user.id && _navigationToken === token;
  if (!force && sameSession && Date.now() - _navigationLoadedAt < 25000) return;
  if (sameSession && _navigationRequest) {
    try { await _navigationRequest; } catch {}
    // The previous route may have cancelled a shared request during login/navigation.
    if (!_dashboardSummary && !_navigationError && !Api.routeSignal?.aborted) return ensureNavigationState(user, force);
    return;
  }
  if (!sameSession) {
    _dashboardSummary = null;
    _navigationError = false;
    _unreadNotificationCount = null;
    _menuBadgeState = { managedAssets: 0, borrowApprovals: 0, returnApprovals: 0, userMgmt: 0 };
  }
  _navigationUserId = user.id;
  _navigationToken = token;
  const request = Api.getDashboardSummary({managed_seen_at: getManagedAssetsSeenAt(user) || undefined});
  _navigationRequest = request;
  try {
    const response = await request;
    if (Api.getToken() !== token || Api.getUser()?.id !== user.id) return;
    _dashboardSummary = response.data;
    _navigationError = false;
    _unreadNotificationCount = response.data.unread;
    _menuBadgeState = {managedAssets: response.data.managed_assets, borrowApprovals: response.data.borrow_approvals,
      returnApprovals: response.data.return_approvals, userMgmt: response.data.registrations};
    _navigationLoadedAt = Date.now();
  } catch (error) {
    if (error.name === 'AbortError') return;
    if (Api.getToken() !== token) return;
    _navigationError = true;
    _unreadNotificationCount = null;
    _menuBadgeState = {managedAssets: null, borrowApprovals: null, returnApprovals: null, userMgmt: null};
  } finally { if (_navigationRequest === request) _navigationRequest = null; }
}

const MENU_ICON_MAP = {
  dashboard: 'home',
  notifications: 'bell',
  'user-mgmt': 'users',
  'system-configs': 'sliders',
  'audit-logs': 'history',
  'asset-list': 'box',
  'managed-assets': 'box',
  properties: 'layers',
  locations: 'mapPin',
  'recent-deleted-assets': 'archiveRestore',
  'my-orders': 'clipboardList',
  'my-returns': 'fileReturn',
  'borrow-approvals': 'clipboardCheck',
  'return-approvals': 'clipboardReturn',
  'borrow-cart': 'clipboardPlus',
};

function menuLink(name, label, extra = {}) {
  return { name, label, icon: MENU_ICON_MAP[name], ...extra };
}

function notificationMenuLink() {
  return menuLink('notifications', '通知中心');
}

function getAdminLinks(user) {
  if (!user) return [];
  if (user.role === 'SUPER_ADMIN') {
    return [
      { type: 'divider', label: '日常使用' },
      menuLink('asset-list', '器材借用'),
      menuLink('borrow-cart', '提交借用单'),
      menuLink('my-orders', '我的订单'),
      { type: 'divider', label: '设备管理' },
      menuLink('managed-assets', '我的器材', { badge: buildMenuBadge('managed-assets', _menuBadgeState.managedAssets) }),
      menuLink('properties', '属性管理'),
      menuLink('locations', '位置管理'),
      menuLink('recent-deleted-assets', '最近删除'),
      { type: 'divider', label: '审批处理' },
      menuLink('borrow-approvals', '借出审批', { badge: buildMenuBadge('borrow-approvals', _menuBadgeState.borrowApprovals) }),
      menuLink('return-approvals', '归还审批', { badge: buildMenuBadge('return-approvals', _menuBadgeState.returnApprovals) }),
      { type: 'divider', label: '系统管理' },
      menuLink('user-mgmt', '用户管理', { badge: buildMenuBadge('user-mgmt', _menuBadgeState.userMgmt) }),
      menuLink('system-configs', '系统配置'),
      menuLink('audit-logs', '审计日志'),
    ];
  }
  if (user.role === 'ASSET_ADMIN') {
    return [
      { type: 'divider', label: '日常使用' },
      menuLink('asset-list', '器材借用'),
      menuLink('borrow-cart', '提交借用单'),
      menuLink('my-orders', '我的订单'),
      { type: 'divider', label: '设备管理' },
      menuLink('managed-assets', '我的器材', { badge: buildMenuBadge('managed-assets', _menuBadgeState.managedAssets) }),
      { type: 'divider', label: '审批处理' },
      menuLink('borrow-approvals', '借出审批', { badge: buildMenuBadge('borrow-approvals', _menuBadgeState.borrowApprovals) }),
      menuLink('return-approvals', '归还审批', { badge: buildMenuBadge('return-approvals', _menuBadgeState.returnApprovals) }),
    ];
  }
  return [];
}

function getUserSidebarLinks() {
  return [
    { type: 'divider', label: '日常使用' },
    menuLink('asset-list', '器材借用'),
    menuLink('borrow-cart', '提交借用单'),
    menuLink('my-orders', '我的订单'),
  ];
}

function getSidebarLinks(user) {
  if (!user) return [];
  if (user.role === 'USER') {
    return getUserSidebarLinks();
  }
  return getAdminLinks(user);
}

function getRoleLabel(user) {
  if (!user) return '';
  if (user.role === 'SUPER_ADMIN') return '超级管理员';
  if (user.role === 'ASSET_ADMIN') return '设备管理员';
  return '普通用户';
}

function renderWorkspace(active, content, options = {}) {
  const user = Api.getUser();
  const admin = user && ['SUPER_ADMIN', 'ASSET_ADMIN'].includes(user.role);
  const links = getSidebarLinks(user).filter(i => i.name);
  const icon = name => `<span aria-hidden="true" class="ll-icon">${Utils.svgIcon(name)}</span>`;
  const current = name => name === active ? ' aria-current="page"' : '';
  const link = (i, withIcon = true) => `<a data-nav="${i.name}" href="#${i.name}"${current(i.name)}>
    ${withIcon ? icon(i.icon) : ''}${i.label}${i.badge || ''}</a>`;
  const menu = (label, entries, name, summary = label) => `<details class="ll-menu ll-menu--${name}">
    <summary aria-label="${label}" class="${entries.some(i => i.name === active) ? 'll-selected' : ''}">${summary}</summary>
    <div class="ll-popover">${entries.map(i => link(i)).join('')}
    ${name === 'account' ? `<button type="button" onclick="handleLogout()">${icon('logout')}退出登录</button>` : ''}</div>
  </details>`;
  const manage = links.filter(i => ['managed-assets', 'properties', 'locations', 'recent-deleted-assets'].includes(i.name));
  const approvals = links.filter(i => ['borrow-approvals', 'return-approvals'].includes(i.name));
  const account = [
    { name: 'profile', icon: 'users', label: '个人中心' },
    ...links.filter(i => ['user-mgmt', 'system-configs', 'audit-logs'].includes(i.name)),
  ];
  const cart = `<a href="#borrow-cart" class="ll-cart"${current('borrow-cart')}>
    ${icon('clipboardList')}借用单<span data-cart-count>${Api.getCart().length}</span></a>`;
  const isCatalog = active === 'asset-list' && content.includes('class="catalog"');
  const notification = { ...notificationMenuLink(), label: '<span class="sr-only">通知中心</span>',
    badge: buildMenuBadge('notifications', _unreadNotificationCount) };
  return `<div class="ll-shell${isCatalog ? ' ll-shell--catalog' : ''}">
    <header class="ll-header">
      <div class="ll-bar">
        <a href="#${admin ? 'dashboard' : 'asset-list'}" class="ll-brand">${icon('box')}Lily Lab</a>
        <nav class="ll-nav" aria-label="主要导航">
          ${link(menuLink('asset-list', '器材借用'), false)}
          ${link(menuLink('my-orders', '我的订单'), false)}
          ${admin ? menu('设备管理', [menuLink('dashboard', '工作台'), ...manage], 'manage') : ''}
          ${admin ? menu('审批', approvals, 'approvals') : ''}
        </nav>
        <div class="ll-actions">${cart}${link(notification)}
          ${menu('账户与设置', account, 'account', `<span class="ll-avatar">${Utils.escapeHtml(Array.from(user?.full_name || user?.username || '我')[0])}</span>`)}
        </div>
      </div>
    </header>
    <main class="ll-content" tabindex="-1">
      ${options.backHref ? `<a class="ll-back" href="#${Utils.escapeHtml(options.backHref)}">${icon('arrowLeft')}${Utils.escapeHtml(options.backLabel || '返回')}</a>` : ''}
      ${content}
    </main>
    ${isCatalog ? `<div class="ll-dock">${cart}</div>` : ''}
  </div>`;
}

function bindMobileTopShell() {
  const shell = document.querySelector('.ll-shell');
  if (!shell) return;
  const menus = [...shell.querySelectorAll('.ll-menu')];
  const closeOthers = target => menus.forEach(el => { if (!el.contains(target)) el.open = false; });
  shell.addEventListener('click', event => {
    closeOthers(event.target);
    if (event.target.closest('.ll-popover a')) closeOthers(null);
  });
  shell.addEventListener('focusin', event => closeOthers(event.target));
  shell.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    const opened = menus.find(el => el.open);
    if (opened) {
      opened.open = false;
      opened.querySelector('summary').focus();
    }
  });
  const title = shell.querySelector('h1')?.textContent.trim();
  document.title = title ? `${title} · Lily Lab` : 'Lily Lab 器材借还';
}

function renderPcLayout(active, content) { return renderWorkspace(active, content); }
function renderUserLayout(active, content) { return renderWorkspace(active, content); }
function renderMobileAdminShell(active, content) { return renderWorkspace(active, content); }
function renderMobileUserShell(active, content, options) { return renderWorkspace(active, content, options); }

async function ensureUnreadCount() {
  if (Api.getToken()) await ensureNavigationState();
}

function buildRouteHref(name, params = {}) {
  const query = new URLSearchParams(params).toString();
  return `#${name}${query ? `?${query}` : ''}`;
}

function renderDashboardStatCard({ value, label, className = '', href = '', hint = '' }) {
  const tagName = href ? 'a' : 'div';
  const hrefAttr = href ? ` href="${href}"` : '';
  const interactiveClass = href ? ' stat-card--interactive' : '';
  const cardClass = `stat-card${interactiveClass} ${className}`.trim();
  return `
    <${tagName}${hrefAttr} class="${cardClass}">
      <div class="stat-card__value">${value == null ? '暂不可用' : value}</div>
      <div class="stat-card__label">${label}</div>
      ${hint ? `<div class="stat-card__hint">${hint}</div>` : ''}
    </${tagName}>`;
}

window.renderPcLayout = renderPcLayout;
window.ensureUnreadCount = ensureUnreadCount;
window.renderUserLayout = renderUserLayout;
window.renderMobileUserShell = renderMobileUserShell;

window.bindMobileTopShell = bindMobileTopShell;

// ===== Dashboard Page =====
Router.register('dashboard', async () => {
  const app = document.getElementById('app');
  const user = Api.getUser();

  if (!user || user.role === 'USER') {
    return Router.navigate('asset-list');
  }

  await ensureUnreadCount();
  const isSuper = user.role === 'SUPER_ADMIN';

  const stats = _dashboardSummary || {};
  const totalAssets = stats.total_assets ?? null, borrowedCount = stats.borrowed_assets ?? null, stockCount = stats.stock_assets ?? null;
  const pendingBorrowTasks = stats.borrow_approvals ?? null, pendingReturnTasks = stats.return_approvals ?? null;
  const pendingRegistrations = stats.registrations ?? null;
  const statsNotice = _navigationError ? `<div class="card" role="alert">统计暂不可用${_dashboardSummary ? '，当前显示上次成功的数据（' + new Date(_navigationLoadedAt).toLocaleTimeString() + '）' : ''}。<button class="btn btn--outline" onclick="_navigationLoadedAt=0;Router.resolve()">重试</button></div>` : '';
  let recentLogs = [];
  let logsFailed = false;
  if (isSuper) {
    try {
      const logRes = await Api.listAuditLogs({ page: 1, page_size: 8 });
      recentLogs = logRes.data.items || [];
    } catch (error) { if (error.name === 'AbortError') throw error; logsFailed = true; }
  }

  const actionLabels = {
    LOGIN_SUCCESS: '登录成功',
    LOGOUT: '退出登录',
    BORROW_ORDER_CREATE: '提交借用单',
    BORROW_ORDER_DELIVER: '确认交付',
    BORROW_ORDER_CANCEL: '取消借用单',
    BORROW_TASK_APPROVE: '通过借出审批',
    BORROW_TASK_REJECT: '驳回借出审批',
    RETURN_ORDER_CREATE: '提交归还单',
    RETURN_TASK_APPROVE: '通过归还审批',
    RETURN_TASK_REJECT: '驳回归还审批',
    RETURN_ORDER_STOCK_IN: '确认入库',
    SYSTEM_CONFIG_UPDATE: '更新系统配置',
  };

  // ----- Super Admin Dashboard -----
  if (isSuper) {
    const mainContent = `
      <div class="dashboard-shell">${statsNotice}
      <div class="page-header">
        <div class="page-header__info">
          <h1 class="page-header__title">系统运营概览</h1>
          <p class="page-header__desc">超级管理员工作台 · 全局视角</p>
        </div>
        <div class="page-header__actions"><span class="tag">SUPER ADMIN</span></div>
      </div>

      ${pendingRegistrations > 0 ? `
      <div class="card card--strong" style="border-left:3px solid var(--danger);padding:16px 18px;display:flex;justify-content:space-between;align-items:center;">
        <div>
          <h4 style="margin:0 0 4px;">🔔 有 ${pendingRegistrations} 个待审核的注册申请</h4>
          <p class="text-sm text-muted">新用户注册后需要超管审核通过才可使用系统。</p>
        </div>
        <a href="#user-mgmt" class="btn btn--primary btn--sm">立即审核</a>
      </div>` : ''}

      <div class="stat-row stat-row--dashboard stat-row--dashboard-primary">
        ${renderDashboardStatCard({
          value: totalAssets,
          label: '全局设备总数',
          className: 'stat-card--accent stat-card--metric-total',
          href: buildRouteHref('managed-assets'),
          hint: '查看全部器材',
        })}
        ${renderDashboardStatCard({
          value: borrowedCount,
          label: '借出中',
          className: 'stat-card--warning stat-card--metric-borrowed',
          href: buildRouteHref('managed-assets', { status: 'BORROWED' }),
          hint: '查看借出器材',
        })}
        ${renderDashboardStatCard({
          value: stockCount,
          label: '在库可借',
          className: 'stat-card--success stat-card--metric-stock',
          href: buildRouteHref('managed-assets', { status: 'IN_STOCK' }),
          hint: '查看在库器材',
        })}
      </div>

      <div class="stat-row stat-row--dashboard" style="margin-top:0;">
        ${renderDashboardStatCard({
          value: pendingBorrowTasks,
          label: '待处理借出审批',
          className: 'stat-card--accent',
          href: buildRouteHref('borrow-approvals'),
          hint: '进入审批队列',
        })}
        ${renderDashboardStatCard({
          value: pendingReturnTasks,
          label: '待处理归还审批',
          className: 'stat-card--warning',
          href: buildRouteHref('return-approvals'),
          hint: '进入审批队列',
        })}
      </div>

      <div class="card stack--md">
        <div class="flex-between gap-md" style="align-items:flex-start;">
          <div>
            <h3>最近操作记录</h3>
            <p class="text-sm text-muted" style="margin-top:6px;">展示最近 8 条系统关键操作，便于快速回看。</p>
          </div>
          <a href="#audit-logs" class="btn btn--outline btn--sm">查看全部日志</a>
        </div>
        ${recentLogs.length === 0 ? `<p class="text-sm text-muted">${logsFailed ? '操作记录加载失败，请重试' : '暂无记录'}</p>` : `
        <div class="table-wrapper">
          <table class="data-table">
            <thead><tr><th style="width:180px;">时间</th><th style="width:190px;">操作</th><th>描述</th></tr></thead>
            <tbody>
              ${recentLogs.map(l => `<tr>
                <td class="text-sm text-muted">${Utils.formatDateTime(l.created_at)}</td>
                <td><span class="chip chip--outline">${Utils.escapeHtml(actionLabels[l.action] || l.action)}</span></td>
                <td class="text-sm">${Utils.escapeHtml(l.description || '-')}</td>
              </tr>`).join('')}
            </tbody>
          </table>
        </div>`}
      </div>
      </div>`;
    app.innerHTML = renderPcLayout('dashboard', mainContent);

  // ----- Asset Admin Dashboard -----
  } else {
    const mainContent = `
      <div class="dashboard-shell">${statsNotice}
      <div class="page-header">
        <div class="page-header__info">
          <h1 class="page-header__title">设备管理工作台</h1>
          <p class="page-header__desc">${Utils.escapeHtml(user.full_name)} · 管理 ${totalAssets ?? '待加载'} 件设备</p>
        </div>
        <div class="page-header__actions"><span class="tag">ASSET ADMIN</span></div>
      </div>

      <div class="stat-row stat-row--dashboard stat-row--dashboard-primary">
        ${renderDashboardStatCard({
          value: totalAssets,
          label: '我的设备总数',
          className: 'stat-card--accent stat-card--metric-total',
          href: buildRouteHref('managed-assets'),
          hint: '查看我的器材',
        })}
        ${renderDashboardStatCard({
          value: borrowedCount,
          label: '借出中',
          className: 'stat-card--warning stat-card--metric-borrowed',
          href: buildRouteHref('managed-assets', { status: 'BORROWED' }),
          hint: '查看借出器材',
        })}
        ${renderDashboardStatCard({
          value: stockCount,
          label: '在库可借',
          className: 'stat-card--success stat-card--metric-stock',
          href: buildRouteHref('managed-assets', { status: 'IN_STOCK' }),
          hint: '查看在库器材',
        })}
      </div>

      <div class="stat-row stat-row--dashboard" style="margin-top:0;">
        ${renderDashboardStatCard({
          value: pendingBorrowTasks,
          label: '待处理借出审批',
          className: 'stat-card--accent',
          href: buildRouteHref('borrow-approvals'),
          hint: '进入审批队列',
        })}
        ${renderDashboardStatCard({
          value: pendingReturnTasks,
          label: '待处理归还审批',
          className: 'stat-card--warning',
          href: buildRouteHref('return-approvals'),
          hint: '进入审批队列',
        })}
      </div>

      <div class="content-row">
        <div class="content-main">
          <div class="card stack--md">
            <h3>快捷操作</h3>
            <div class="stack--sm">
              <a href="#managed-assets" class="btn btn--primary btn--full">管理我的器材</a>
              <a href="#borrow-approvals" class="btn btn--outline btn--full">处理借出审批 ${pendingBorrowTasks > 0 ? `<span class="chip chip--danger" style="margin-left:6px;">${pendingBorrowTasks}</span>` : ''}</a>
              <a href="#return-approvals" class="btn btn--outline btn--full">处理归还审批 ${pendingReturnTasks > 0 ? `<span class="chip chip--danger" style="margin-left:6px;">${pendingReturnTasks}</span>` : ''}</a>
            </div>
          </div>
        </div>
      </div>
      </div>`;
    app.innerHTML = renderPcLayout('dashboard', mainContent);
  }
});
