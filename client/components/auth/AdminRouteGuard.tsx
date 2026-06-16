'use client';

import { AuthUser } from '@/lib/auth-api';
import { isRoleInAllowlist } from '@/lib/role-access';

import { RouteGuard } from './RouteGuard';

interface AdminRouteGuardProps {
  children: React.ReactNode;
}

function isAdmin(user: AuthUser): boolean {
  return isRoleInAllowlist(user.role);
}

export function AdminRouteGuard({ children }: AdminRouteGuardProps) {
  return (
    <RouteGuard authorize={isAdmin} unauthorizedRedirect="/chatbot">
      {children}
    </RouteGuard>
  );
}
