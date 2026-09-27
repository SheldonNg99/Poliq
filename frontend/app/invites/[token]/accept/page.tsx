import { AcceptInviteForm } from "@/components/accept-invite-form";

/**
 * Public route: middleware and the app shell both treat `/invites/` as signed out,
 * because claiming an invitation is what issues the session in the first place.
 */
export default function AcceptInvitePage({ params }: { params: { token: string } }) {
  return <AcceptInviteForm token={params.token} />;
}
