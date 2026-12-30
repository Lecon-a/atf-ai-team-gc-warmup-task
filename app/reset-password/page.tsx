import { ResetPasswordForm } from "@/components/PasswordRecoveryForm";

export default async function ResetPasswordPage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string | string[] }>;
}) {
  const query = await searchParams;
  const token = typeof query.token === "string" ? query.token : "";
  return <ResetPasswordForm token={token} />;
}
