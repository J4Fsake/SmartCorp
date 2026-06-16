'use client';

import { RouteGuard } from './RouteGuard';

interface AuthRouteGuardProps {
  children: React.ReactNode;
}

// Login-only guard: any authenticated user passes; 401 → /login.
export function AuthRouteGuard({ children }: AuthRouteGuardProps) {
  return <RouteGuard>{children}</RouteGuard>;
}
