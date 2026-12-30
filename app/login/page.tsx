import AuthForm from "@/components/AuthForm";

const oauthErrorMessages: Record<string, string> = {
  oauth_failed: "Sign-in with that provider failed. Please try again.",
  oauth_state: "The sign-in request expired or was invalid. Please try again.",
};

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string | string[]; next?: string | string[] }>;
}) {
  const query = await searchParams;
  const errorCode = typeof query.error === "string" ? query.error : "";
  const returnTo = typeof query.next === "string" ? query.next : "/";
  return (
    <AuthForm
      mode="login"
      initialError={oauthErrorMessages[errorCode] ?? ""}
      returnTo={returnTo}
    />
  );
}
