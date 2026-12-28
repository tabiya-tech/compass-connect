import React, { ReactElement, useState } from "react";
import type { Meta, StoryObj } from "@storybook/react";
import { Box, useTheme } from "@mui/material";
import { action } from "@storybook/addon-actions";
import { expect, within } from "@storybook/test";
import { nanoid } from "nanoid";
import ChatPage, { DATA_TEST_ID } from "./ChatPage";
import { DATA_TEST_ID as CHAT_VIEW_DATA_TEST_ID } from "src/chat/ChatView/ChatView";
import { IChatMessage } from "src/chat/Chat.types";
import { ConversationMessageSender, QuickReplyOption } from "src/chat/ChatService/ChatService.types";
import AgentChatMessage, {
  AgentChatMessageProps,
  AGENT_CHAT_MESSAGE_TYPE,
} from "src/chat/chatMessage/agentChatMessage/AgentChatMessage";
import UserChatMessage, {
  UserChatMessageProps,
  USER_CHAT_MESSAGE_TYPE,
} from "src/chat/chatMessage/userChatMessage/UserChatMessage";
import TypingChatMessage, {
  TypingChatMessageProps,
  TYPING_CHAT_MESSAGE_TYPE,
} from "src/chat/chatMessage/typingChatMessage/TypingChatMessage";
import Sidebar from "src/theme/Sidebar/Sidebar";
import SidebarService from "src/home/components/Sidebar/SidebarService";
import SkillsDiscoverySidebar from "src/home/components/Sidebar/SkillsDiscoverySidebar";
import { ConversationPhase, defaultCurrentPhase } from "src/chat/chatProgressbar/types";
import CareerExplorerSidebar from "src/home/components/Sidebar/CareerExplorerSidebar";
import ModuleHandoffBanner, {
  DATA_TEST_ID as MODULE_HANDOFF_BANNER_DATA_TEST_ID,
} from "src/home/components/ModuleHandoffBanner/ModuleHandoffBanner";
import { IsOnlineContext } from "src/app/isOnlineProvider/IsOnlineProvider";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";

// ─── Helpers ─────────────────────────────────────────────────────────────────

const createMessage = (
  message: string,
  sender: ConversationMessageSender,
  type: string = USER_CHAT_MESSAGE_TYPE
): IChatMessage<any> => {
  const payload = {
    message_id: nanoid(),
    sender,
    message,
    sent_at: new Date().toISOString(),
    type,
    reaction: null,
  };

  let component: (props: any) => ReactElement<any>;
  if (type === TYPING_CHAT_MESSAGE_TYPE) {
    component = (props) => <TypingChatMessage {...(props as TypingChatMessageProps)} />;
  } else {
    component =
      sender === ConversationMessageSender.USER
        ? (props) => <UserChatMessage {...(props as UserChatMessageProps)} />
        : (props) => <AgentChatMessage {...(props as AgentChatMessageProps)} />;
  }

  return { type: payload.type, message_id: payload.message_id, sender: payload.sender, payload, component };
};

const sampleConversation: IChatMessage<any>[] = [
  createMessage(
    "Hello! I'm Compass, your career exploration assistant. What kind of work have you done before?",
    ConversationMessageSender.COMPASS,
    AGENT_CHAT_MESSAGE_TYPE
  ),
  createMessage("I worked as a baker for 5 years.", ConversationMessageSender.USER, USER_CHAT_MESSAGE_TYPE),
  createMessage(
    "That's wonderful! Baking involves many valuable skills. Can you tell me more about your day-to-day responsibilities?",
    ConversationMessageSender.COMPASS,
    AGENT_CHAT_MESSAGE_TYPE
  ),
];

const FIRST_MESSAGE_TEXT = "Welcome! Let's build your profile together.";
const LAST_MESSAGE_TEXT = "Thank you for sharing your experience! Your profile is ready.";

const longConversation: IChatMessage<any>[] = [
  createMessage(FIRST_MESSAGE_TEXT, ConversationMessageSender.COMPASS, AGENT_CHAT_MESSAGE_TYPE),
  ...Array.from({ length: 15 }, (_, index) => [
    createMessage(`Tell me about experience ${index + 1}.`, ConversationMessageSender.COMPASS, AGENT_CHAT_MESSAGE_TYPE),
    createMessage(`In experience ${index + 1} I worked as a baker.`, ConversationMessageSender.USER),
  ]).flat(),
  createMessage(LAST_MESSAGE_TEXT, ConversationMessageSender.COMPASS, AGENT_CHAT_MESSAGE_TYPE),
];

const sampleQuickReplies: QuickReplyOption[] = [
  { label: "I managed inventory" },
  { label: "I trained new employees" },
  { label: "I handled customer orders" },
];

// ─── Stubs for sidebar services ──────────────────────────────────────────────

const stubSkillsSidebar = () => {
  (SidebarService.getInstance() as any).getSkillsData = async () => ({
    skills: ["Communication", "Teamwork", "Time management", "Customer service", "Attention to detail"],
  });
};

const stubCareerExplorerSidebar = () => {
  (SidebarService.getInstance() as any).getSectorData = async () => ({
    sectors: [
      {
        id: "agri",
        emoji: "🌾",
        name: "Agriculture",
        salaryRange: "K3 000–K6 000",
        description: "Zambia's largest employer with growing agri-business opportunities.",
      },
      {
        id: "tourism",
        emoji: "🦁",
        name: "Tourism",
        salaryRange: "K4 000–K8 000",
        description: "Wildlife lodges and national parks drive strong demand for hospitality staff.",
      },
    ],
  });
};

// ─── Meta ─────────────────────────────────────────────────────────────────────

const meta: Meta<typeof ChatPage> = {
  title: "Chat/ChatPage",
  component: ChatPage,
  tags: ["autodocs"],
  parameters: {
    layout: "fullscreen",
    docs: {
      description: {
        component:
          "Full-height page layout that centres the ChatView (max-width 50%) and optionally anchors a sidebar to the right edge of the viewport (max-width 10rem, hidden on mobile).",
      },
    },
  },
  decorators: [
    (Story) => {
      const mockService = UserPreferencesStateService.getInstance();
      mockService.getActiveSessionId = () => 1234;
      mockService.activeSessionHasCustomerSatisfactionRating = () => false;
      mockService.activeSessionHasOverallFeedback = () => false;

      return (
        <IsOnlineContext.Provider value={true}>
          <Box sx={{ height: "100vh", display: "flex", flexDirection: "column", overflow: "hidden" }}>
            <Story />
          </Box>
        </IsOnlineContext.Provider>
      );
    },
  ],
};

export default meta;
type Story = StoryObj<typeof ChatPage>;

// ─── Stories ─────────────────────────────────────────────────────────────────

export const Default: Story = {
  name: "Default — no sidebar",
  args: {
    chatViewProps: {
      messages: sampleConversation,
      messageFieldProps: {
        handleSend: action("Message sent"),
        aiIsTyping: false,
        isChatFinished: false,
      },
    },
  },
  parameters: {
    docs: {
      description: {
        story: "ChatPage with only the centred chat area and no sidebar.",
      },
    },
  },
};

export const WithQuickReplies: Story = {
  name: "With quick replies — no sidebar",
  args: {
    chatViewProps: {
      messages: sampleConversation,
      quickReplyOptions: sampleQuickReplies,
      onQuickReplyClick: action("Quick reply clicked"),
      messageFieldProps: {
        handleSend: action("Message sent"),
        aiIsTyping: false,
        isChatFinished: false,
      },
    },
  },
  parameters: {
    docs: {
      description: {
        story: "ChatPage with quick-reply buttons above the input field.",
      },
    },
  },
};

export const WithSkillsSidebar: Story = {
  name: "With Skills Discovery sidebar",
  decorators: [
    (Story) => {
      stubSkillsSidebar();
      return <Story />;
    },
  ],
  args: {
    chatViewProps: {
      messages: sampleConversation,
      quickReplyOptions: sampleQuickReplies,
      onQuickReplyClick: action("Quick reply clicked"),
      messageFieldProps: {
        handleSend: action("Message sent"),
        aiIsTyping: false,
        isChatFinished: false,
      },
    },
    sidebar: (
      <SkillsDiscoverySidebar
        currentPhase={{
          ...defaultCurrentPhase,
          phase: ConversationPhase.COLLECT_EXPERIENCES,
          percentage: 30,
          current: 1,
          total: 3,
        }}
      />
    ),
  },
  parameters: {
    docs: {
      description: {
        story:
          "ChatPage with the SkillsDiscoverySidebar anchored to the right edge. Sidebar is hidden on screens narrower than md.",
      },
    },
  },
};

export const WithCareerExplorerSidebar: Story = {
  name: "With Career Explorer sidebar",
  decorators: [
    (Story) => {
      stubCareerExplorerSidebar();
      return <Story />;
    },
  ],
  args: {
    chatViewProps: {
      messages: sampleConversation,
      messageFieldProps: {
        handleSend: action("Message sent"),
        aiIsTyping: false,
        isChatFinished: false,
      },
    },
    sidebar: <CareerExplorerSidebar />,
  },
  parameters: {
    docs: {
      description: {
        story: "ChatPage with the CareerExplorerSidebar showing explored sectors.",
      },
    },
  },
};

export const WithCustomSidebar: Story = {
  name: "With custom sidebar content",
  args: {
    chatViewProps: {
      messages: sampleConversation,
      messageFieldProps: {
        handleSend: action("Message sent"),
        aiIsTyping: false,
        isChatFinished: false,
      },
    },
    sidebar: (
      <Sidebar title="Progress">
        <Box sx={{ fontSize: "0.75rem", color: "text.secondary", lineHeight: 1.6 }}>Step 1 of 4 — Work history</Box>
      </Sidebar>
    ),
  },
  parameters: {
    docs: {
      description: {
        story: "ChatPage with arbitrary sidebar content passed via the sidebar prop.",
      },
    },
  },
};

export const AITyping: Story = {
  name: "AI typing — no sidebar",
  args: {
    chatViewProps: {
      messages: [...sampleConversation, createMessage("", ConversationMessageSender.COMPASS, TYPING_CHAT_MESSAGE_TYPE)],
      messageFieldProps: {
        handleSend: action("Message sent"),
        aiIsTyping: true,
        isChatFinished: false,
      },
    },
  },
  parameters: {
    docs: {
      description: {
        story: "ChatPage while the AI is composing a response.",
      },
    },
  },
};

export const ChatFinished: Story = {
  name: "Chat finished — with sidebar",
  decorators: [
    (Story) => {
      stubSkillsSidebar();
      return <Story />;
    },
  ],
  args: {
    chatViewProps: {
      messages: [
        ...sampleConversation,
        createMessage(
          "Thank you for sharing your experience! You've identified many valuable skills. Good luck with your career journey.",
          ConversationMessageSender.COMPASS,
          AGENT_CHAT_MESSAGE_TYPE
        ),
      ],
      messageFieldProps: {
        handleSend: action("Message sent"),
        aiIsTyping: false,
        isChatFinished: true,
      },
    },
    sidebar: (
      <SkillsDiscoverySidebar
        currentPhase={{
          ...defaultCurrentPhase,
          phase: ConversationPhase.COLLECT_EXPERIENCES,
          percentage: 30,
          current: 1,
          total: 3,
        }}
      />
    ),
  },
  parameters: {
    docs: {
      description: {
        story: "ChatPage with a finished conversation and the skills sidebar visible.",
      },
    },
  },
};

export const ChatFinishedWithNextModule: Story = {
  name: "Chat finished — long conversation with next module banner",
  args: {
    chatViewProps: {
      messages: longConversation,
      messageFieldProps: {
        handleSend: action("Message sent"),
        aiIsTyping: false,
        isChatFinished: true,
      },
    },
    belowChatView: <ModuleHandoffBanner nextModuleLabel="Career Explorer" nextModuleRoute="/career-explorer" />,
  },
  play: async ({ canvasElement }) => {
    // GIVEN a finished conversation that is long enough to scroll, with the next module banner below it
    const canvas = within(canvasElement);
    const page = canvas.getByTestId(DATA_TEST_ID.CHAT_PAGE_CONTAINER);
    const messagesArea = canvas.getByTestId(CHAT_VIEW_DATA_TEST_ID.CHAT_VIEW_MESSAGES_AREA);
    await expect(messagesArea.scrollHeight).toBeGreaterThan(messagesArea.clientHeight);

    // THEN expect everything to fit in the page, so that only the messages area scrolls
    await expect(page.scrollHeight).toBe(page.clientHeight);
    // AND expect the button to the next module to be inside the page
    const nextModuleButton = canvas.getByTestId(MODULE_HANDOFF_BANNER_DATA_TEST_ID.BUTTON);
    await expect(nextModuleButton.getBoundingClientRect().bottom).toBeLessThanOrEqual(
      page.getBoundingClientRect().bottom
    );

    // WHEN the user scrolls to the top of the conversation
    messagesArea.scrollTo({ top: 0, behavior: "instant" });
    // THEN expect the first message to be inside the messages area
    await expect(canvas.getByText(FIRST_MESSAGE_TEXT).getBoundingClientRect().top).toBeGreaterThanOrEqual(
      messagesArea.getBoundingClientRect().top
    );

    // WHEN the user scrolls to the bottom of the conversation
    messagesArea.scrollTo({ top: messagesArea.scrollHeight, behavior: "instant" });
    // THEN expect the last message to be above the input area
    await expect(canvas.getByText(LAST_MESSAGE_TEXT).getBoundingClientRect().bottom).toBeLessThanOrEqual(
      canvas.getByTestId(CHAT_VIEW_DATA_TEST_ID.CHAT_VIEW_INPUT_AREA).getBoundingClientRect().top
    );
  },
  parameters: {
    docs: {
      description: {
        story:
          "ChatPage after a long conversation has finished. The whole conversation can be scrolled while the next module banner stays visible.",
      },
    },
  },
};

// ─── Interactive story ────────────────────────────────────────────────────────

const InteractiveChatPage: React.FC = () => {
  const theme = useTheme();
  const [messages, setMessages] = useState<IChatMessage<any>[]>([
    createMessage(
      "Hello! I'm Compass. Tell me about your work experience.",
      ConversationMessageSender.COMPASS,
      AGENT_CHAT_MESSAGE_TYPE
    ),
  ]);
  const [aiIsTyping, setAiIsTyping] = useState(false);
  const [quickReplies, setQuickReplies] = useState<QuickReplyOption[] | null>([
    { label: "I worked in retail" },
    { label: "I worked in food service" },
    { label: "I worked in construction" },
  ]);

  const handleSend = (message: string) => {
    setMessages((prev) => [...prev, createMessage(message, ConversationMessageSender.USER, USER_CHAT_MESSAGE_TYPE)]);
    setQuickReplies(null);
    setAiIsTyping(true);
    setTimeout(() => {
      setAiIsTyping(false);
      setMessages((prev) => [
        ...prev,
        createMessage(
          `Thanks for sharing! "${message}" sounds like valuable experience. Would you like to tell me more?`,
          ConversationMessageSender.COMPASS,
          AGENT_CHAT_MESSAGE_TYPE
        ),
      ]);
      setQuickReplies([{ label: "Yes, tell me more" }, { label: "Move on" }]);
    }, 1500);
  };

  return (
    <ChatPage
      chatViewProps={{
        messages: aiIsTyping
          ? [...messages, createMessage("", ConversationMessageSender.COMPASS, TYPING_CHAT_MESSAGE_TYPE)]
          : messages,
        quickReplyOptions: quickReplies,
        onQuickReplyClick: handleSend,
        messageFieldProps: {
          handleSend,
          aiIsTyping,
          isChatFinished: false,
          fillColor: theme.palette.secondary.main,
        },
      }}
      sidebar={
        <Sidebar title="Skills">
          <Box sx={{ fontSize: "0.75rem", color: "text.secondary" }}>Skills will appear here as you chat.</Box>
        </Sidebar>
      }
    />
  );
};

export const Interactive: Story = {
  render: () => <InteractiveChatPage />,
  parameters: {
    docs: {
      description: {
        story: "Fully interactive ChatPage — type a message or click a quick reply to see the conversation flow.",
      },
    },
  },
};
