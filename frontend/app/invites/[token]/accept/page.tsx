import { AcceptInviteForm } from "@/components/accept-invite-form";

/**
 * Reachable signed out and signed in alike. Claiming an invitation is authorized
 * by the token in the URL, so middleware lets it through whatever session the
 * browser holds, and the app shell renders it without the app chrome.
 */
export default function AcceptInvitePage({ params }: { params: { token: string } }) {
  return <AcceptInviteForm token={params.token} />;
}
