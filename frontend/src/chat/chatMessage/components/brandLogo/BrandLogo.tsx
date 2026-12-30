import React from "react";
import { getChatAvatarUrl } from "src/envService";
import { NEUTRAL_BRANDING_ASSETS } from "src/branding/neutralBranding";

const BrandLogo: React.FC = () => {
  // without a configured avatar, the neutral one is shown, never another partner's
  const chatAvatarUrl = getChatAvatarUrl() || NEUTRAL_BRANDING_ASSETS.chatAvatar;
  return (
    <img
      src={chatAvatarUrl}
      alt="brand logo"
      width={44}
      height={44}
      style={{ borderRadius: "50%", objectFit: "contain" }}
    />
  );
};

export default BrandLogo;
