import { AuthRouteGuard } from '@/components/auth/AuthRouteGuard';

export default function ChatbotLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <AuthRouteGuard>{children}</AuthRouteGuard>;
}
