import React, { createContext, useContext, ReactNode, useState, useMemo } from "react";
import { FeedbackStatus } from "src/feedback/overallFeedback/feedbackForm/FeedbackForm";
import { PersistentStorageService } from "src/app/PersistentStorageService/PersistentStorageService";
import { IChatMessage } from "src/chat/Chat.types";

interface ChatContextType {
  handleOpenExperiencesDrawer: () => void;
  removeMessage: (messageId: string) => void;
  addMessage: (message: IChatMessage<any>) => void;
  feedbackStatus: FeedbackStatus;
  setFeedbackStatus: (status: FeedbackStatus) => void;
  isAccountConverted: boolean;
  setIsAccountConverted: (converted: boolean) => void;
  isLinkingSkills: boolean;
  linkingSkillsFailed: boolean;
  hasProcessedExperiences: boolean;
  retryLinkPendingSkills: () => void;
}

export const ChatContext = createContext<ChatContextType | null>(null);

const noop = () => {};

interface ChatProviderProps {
  children: ReactNode;
  handleOpenExperiencesDrawer: () => void;
  removeMessageFromChat: (messageId: string) => void;
  addMessageToChat: (message: IChatMessage<any>) => void;
  isLinkingSkills?: boolean;
  linkingSkillsFailed?: boolean;
  hasProcessedExperiences?: boolean;
  retryLinkPendingSkills?: () => void;
}

export const ChatProvider: React.FC<ChatProviderProps> = ({
  children,
  handleOpenExperiencesDrawer,
  removeMessageFromChat,
  addMessageToChat,
  isLinkingSkills = false,
  linkingSkillsFailed = false,
  hasProcessedExperiences = false,
  retryLinkPendingSkills = noop,
}) => {
  const [feedbackStatus, setFeedbackStatus] = useState<FeedbackStatus>(FeedbackStatus.NOT_STARTED);
  const [isAccountConverted, setIsAccountConverted] = useState<boolean>(PersistentStorageService.getAccountConverted());

  const value = useMemo(
    () => ({
      handleOpenExperiencesDrawer,
      removeMessage: removeMessageFromChat,
      addMessage: addMessageToChat,
      feedbackStatus,
      setFeedbackStatus,
      isAccountConverted,
      setIsAccountConverted: (converted: boolean) => {
        PersistentStorageService.setAccountConverted(converted);
        setIsAccountConverted(converted);
      },
      isLinkingSkills,
      linkingSkillsFailed,
      hasProcessedExperiences,
      retryLinkPendingSkills,
    }),
    [
      feedbackStatus,
      handleOpenExperiencesDrawer,
      isAccountConverted,
      removeMessageFromChat,
      addMessageToChat,
      isLinkingSkills,
      linkingSkillsFailed,
      hasProcessedExperiences,
      retryLinkPendingSkills,
    ]
  );

  return <ChatContext.Provider value={value}>{children}</ChatContext.Provider>;
};

export const useChatContext = () => {
  const context = useContext(ChatContext);
  if (!context) {
    throw new Error("useChatContext must be used within a ChatProvider");
  }
  return context;
};
