import Link from "next/link";
import { FlaskConical } from "lucide-react";

export default function SignupPage() {
  return (
    <div className="min-h-screen flex items-center justify-center px-6">
      <div className="w-full max-w-sm">
        <div className="flex items-center justify-center gap-2.5 mb-8">
          <div className="relative">
            <div className="relative flex h-8 w-8 items-center justify-center rounded-sm bg-accent">
              <FlaskConical className="h-4 w-4 text-white" />
            </div>
          </div>
          <span className="font-serif text-lg font-medium tracking-tight text-ink">Poliq</span>
        </div>

        <div className="rounded-sm border border-line bg-surface p-6">
          <h1 className="text-base font-medium text-ink mb-1">Private demo</h1>
          <p className="text-xs text-muted">AITO Tech is currently in private demo. Contact us at aito.tech.kai@gmail.com for access.</p>
        </div>

        <p className="mt-4 text-center text-2xs text-muted">
          Have an account?{" "}
          <Link href="/login" className="text-accent hover:text-accent">
            Sign in
          </Link>
        </p>
      </div>
    </div>
  );
}
