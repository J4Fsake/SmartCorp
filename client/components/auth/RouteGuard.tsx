'use client';

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';

import { AuthApiError, AuthUser, getCurrentUser } from '@/lib/auth-api';

interface RouteGuardProps {
  children: React.ReactNode;
  // Optional extra check beyond "is logged in". Return false to bounce the user
  // to `unauthorizedRedirect`. Keep the reference stable (module-level fn) so the
  // access check does not re-run on every render.
  authorize?: (user: AuthUser) => boolean;
  unauthorizedRedirect?: string;
  fallback?: React.ReactNode;
}

export function RouteGuard({
  children,
  authorize,
  unauthorizedRedirect = '/login',
  fallback,
}: RouteGuardProps) {
  const router = useRouter();
  const [isAuthorized, setIsAuthorized] = useState(false);

  useEffect(() => {
    let mounted = true;

    async function checkAccess() {
      try {
        const user = await getCurrentUser();
        if (authorize && !authorize(user)) {
          router.replace(unauthorizedRedirect);
          return;
        }

        if (mounted) {
          setIsAuthorized(true);
        }
      } catch (error) {
        if (error instanceof AuthApiError && error.status === 401) {
          router.replace('/login');
          return;
        }

        router.replace('/login');
      }
    }

    void checkAccess();

    return () => {
      mounted = false;
    };
  }, [router, authorize, unauthorizedRedirect]);

  if (!isAuthorized) {
    return fallback ?? <div className="px-8 py-10 text-sm text-slate-500">Checking access...</div>;
  }

  return <>{children}</>;
}
