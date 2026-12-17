import { call, type Profile } from "./client";

export type SshSetup = {
  verified: boolean;
  host: string;
  fingerprint: string;
  missing_tools: string[];
};

// Each retry approves exactly the fingerprint that the operator has checked.
export async function verifyRoute(
  profile: Profile,
  password: string | undefined,
  deployment: boolean,
  approve: (key: SshSetup) => Promise<boolean>,
) {
  if (!deployment && (profile.direct || profile.url)) return true;
  let approved: SshSetup | undefined;
  for (;;) {
    const result: SshSetup = await call("ssh_setup", { profile, password, deployment, approved });
    if (result.verified) return true;
    if (result.missing_tools.length) {
      throw new Error(`Missing ${result.missing_tools.join(", ")}. Install OpenSSH Client in system settings, then restart Studio. If the service is running, you can use Direct HTTP to connect.`);
    }
    if (!result.fingerprint || !result.host) throw new Error("SSH did not return a host key.");
    if (!await approve(result)) return false;
    approved = result;
  }
}
