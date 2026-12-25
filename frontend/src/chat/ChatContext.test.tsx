// mute the console
import "src/_test_utilities/consoleMock";

import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { ChatProvider, useChatContext } from "./ChatContext";
import { FeedbackStatus } from "src/feedback/overallFeedback/feedbackForm/FeedbackForm";
import { PersistentStorageService } from "src/app/PersistentStorageService/PersistentStorageService";
import { ConversationMessageSender } from "src/chat/ChatService/ChatService.types";
import AgentChatMessage, { AgentChatMessageProps } from "src/chat/chatMessage/agentChatMessage/AgentChatMessage";
import { AGENT_CHAT_MESSAGE_TYPE } from "src/chat/chatMessage/agentChatMessage/AgentChatMessage";

// Mock PersistentStorageService
jest.mock("src/app/PersistentStorageService/PersistentStorageService", () => ({
  PersistentStorageService: {
    getAccountConverted: jest.fn(),
    setAccountConverted: jest.fn(),
  },
}));

describe("ChatContext", () => {
  const mockHandleOpenExperiencesDrawer = jest.fn();
  const mockRemoveMessage = jest.fn();
  const mockAddMessage = jest.fn();
  const FIXED_TIMESTAMP = "2025-05-09T15:17:09.080Z";

  beforeEach(() => {
    jest.clearAllMocks();
    (PersistentStorageService.getAccountConverted as jest.Mock).mockReturnValue(false);
  });

  const TestComponent = () => {
    const {
      handleOpenExperiencesDrawer,
      removeMessage,
      addMessage,
      feedbackStatus,
      setFeedbackStatus,
      isAccountConverted,
      setIsAccountConverted,
      isLinkingSkills,
      linkingSkillsFailed,
      hasProcessedExperiences,
      retryLinkPendingSkills,
    } = useChatContext();

    const messageData = {
      message_id: "test-message",
      message: "Test message",
      sender: ConversationMessageSender.COMPASS,
      sent_at: FIXED_TIMESTAMP,
      type: AGENT_CHAT_MESSAGE_TYPE,
      reaction: null,
    };

    return (
      <div>
        <button onClick={() => handleOpenExperiencesDrawer()}>Open Drawer</button>
        <button onClick={() => removeMessage("test-message")}>Remove Message</button>
        <button
          onClick={() =>
            addMessage({
              type: AGENT_CHAT_MESSAGE_TYPE,
              message_id: messageData.message_id,
              sender: messageData.sender,
              payload: messageData,
              component: (props) => <AgentChatMessage {...(props as AgentChatMessageProps)} />,
            })
          }
        >
          Add Message
        </button>
        <button onClick={() => setFeedbackStatus(FeedbackStatus.SUBMITTED)}>Set Feedback</button>
        <button onClick={() => setIsAccountConverted(true)}>Convert Account</button>
        <button onClick={() => retryLinkPendingSkills()}>Retry Linking</button>
        <div data-testid="feedback-status">{feedbackStatus}</div>
        <div data-testid="account-converted">{isAccountConverted.toString()}</div>
        <div data-testid="is-linking-skills">{isLinkingSkills.toString()}</div>
        <div data-testid="linking-skills-failed">{linkingSkillsFailed.toString()}</div>
        <div data-testid="has-processed-experiences">{hasProcessedExperiences.toString()}</div>
      </div>
    );
  };

  test("should provide context values to children", () => {
    render(
      <ChatProvider
        handleOpenExperiencesDrawer={mockHandleOpenExperiencesDrawer}
        removeMessageFromChat={mockRemoveMessage}
        addMessageToChat={mockAddMessage}
      >
        <TestComponent />
      </ChatProvider>
    );

    expect(screen.getByTestId("feedback-status")).toHaveTextContent(FeedbackStatus.NOT_STARTED);
    expect(screen.getByTestId("account-converted")).toHaveTextContent("false");
    expect(screen.getByTestId("is-linking-skills")).toHaveTextContent("false");
    expect(screen.getByTestId("linking-skills-failed")).toHaveTextContent("false");
  });

  test("should expose skill linking state and retry callback when provided", () => {
    // GIVEN skill linking state and a retry callback
    const givenRetryLinkPendingSkills = jest.fn();

    // WHEN ChatProvider is rendered with skill linking props
    render(
      <ChatProvider
        handleOpenExperiencesDrawer={mockHandleOpenExperiencesDrawer}
        removeMessageFromChat={mockRemoveMessage}
        addMessageToChat={mockAddMessage}
        isLinkingSkills={true}
        linkingSkillsFailed={true}
        hasProcessedExperiences={true}
        retryLinkPendingSkills={givenRetryLinkPendingSkills}
      >
        <TestComponent />
      </ChatProvider>
    );

    // THEN expect the context to expose the linking state
    expect(screen.getByTestId("is-linking-skills")).toHaveTextContent("true");
    expect(screen.getByTestId("linking-skills-failed")).toHaveTextContent("true");
    expect(screen.getByTestId("has-processed-experiences")).toHaveTextContent("true");

    // WHEN retryLinkPendingSkills is invoked
    fireEvent.click(screen.getByText("Retry Linking"));

    // THEN expect the provided retry callback to be called once
    expect(givenRetryLinkPendingSkills).toHaveBeenCalledTimes(1);
  });

  test("should call handleOpenExperiencesDrawer when button is clicked", async () => {
    render(
      <ChatProvider
        handleOpenExperiencesDrawer={mockHandleOpenExperiencesDrawer}
        removeMessageFromChat={mockRemoveMessage}
        addMessageToChat={mockAddMessage}
      >
        <TestComponent />
      </ChatProvider>
    );

    fireEvent.click(screen.getByText("Open Drawer"));
    expect(mockHandleOpenExperiencesDrawer).toHaveBeenCalled();
  });

  test("should call removeMessage when button is clicked", () => {
    render(
      <ChatProvider
        handleOpenExperiencesDrawer={mockHandleOpenExperiencesDrawer}
        removeMessageFromChat={mockRemoveMessage}
        addMessageToChat={mockAddMessage}
      >
        <TestComponent />
      </ChatProvider>
    );

    fireEvent.click(screen.getByText("Remove Message"));
    expect(mockRemoveMessage).toHaveBeenCalledWith("test-message");
  });

  test("should call addMessage when button is clicked", () => {
    const messageData = {
      message_id: "test-message",
      sender: ConversationMessageSender.COMPASS,
      message: "Test message",
      sent_at: FIXED_TIMESTAMP,
      type: AGENT_CHAT_MESSAGE_TYPE,
      reaction: null,
    };

    render(
      <ChatProvider
        handleOpenExperiencesDrawer={mockHandleOpenExperiencesDrawer}
        removeMessageFromChat={mockRemoveMessage}
        addMessageToChat={mockAddMessage}
      >
        <TestComponent />
      </ChatProvider>
    );

    fireEvent.click(screen.getByText("Add Message"));
    expect(mockAddMessage).toHaveBeenCalledWith({
      component: expect.any(Function),
      message_id: messageData.message_id,
      payload: messageData,
      sender: messageData.sender,
      type: messageData.type,
    });
  });

  test("should update feedback status when setFeedbackStatus is called", () => {
    render(
      <ChatProvider
        handleOpenExperiencesDrawer={mockHandleOpenExperiencesDrawer}
        removeMessageFromChat={mockRemoveMessage}
        addMessageToChat={mockAddMessage}
      >
        <TestComponent />
      </ChatProvider>
    );

    fireEvent.click(screen.getByText("Set Feedback"));
    expect(screen.getByTestId("feedback-status")).toHaveTextContent(FeedbackStatus.SUBMITTED);
  });

  test("should update account converted status and persist it", () => {
    render(
      <ChatProvider
        handleOpenExperiencesDrawer={mockHandleOpenExperiencesDrawer}
        removeMessageFromChat={mockRemoveMessage}
        addMessageToChat={mockAddMessage}
      >
        <TestComponent />
      </ChatProvider>
    );

    fireEvent.click(screen.getByText("Convert Account"));
    expect(screen.getByTestId("account-converted")).toHaveTextContent("true");
    expect(PersistentStorageService.setAccountConverted).toHaveBeenCalledWith(true);
  });

  test("should throw error when useChatContext is used outside provider", () => {
    const consoleError = jest.spyOn(console, "error").mockImplementation(() => {});
    expect(() => render(<TestComponent />)).toThrow("useChatContext must be used within a ChatProvider");
    consoleError.mockRestore();
  });
});
