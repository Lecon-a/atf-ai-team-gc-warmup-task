import AuthForm from "@/components/AuthForm";

export default async function SignupPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string | string[] }>;
}) {
  const query = await searchParams;
  const returnTo = typeof query.next === "string" ? query.next : "/";
  return <AuthForm mode="signup" returnTo={returnTo} />;
}
