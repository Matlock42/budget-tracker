Design System
A technical, collaborative interface system inspired by the visual language of Foxglove, Discord, and GitHub, built around the Solarized color palette. The goal is to feel precise, dense, calm, developer-focused, and highly usable without becoming visually sterile.
1. Design Philosophy
Core Principles
Information density without visual noise
Favor compact layouts and efficient use of space.
Keep secondary information visually subordinate.
Use whitespace to establish hierarchy rather than decoration.
Technical clarity
Interfaces should feel like professional developer tooling.
Prefer explicit labels, predictable controls, monospace typography for technical content, and structured data.
Dark-first, light-capable
The primary experience should use Solarized Dark.
Solarized Light should be treated as a first-class theme rather than an afterthought.
Functional color
Color communicates state, hierarchy, and interaction.
Avoid using color purely for decoration.
Solarized accent colors should have semantic meaning wherever possible.
Quiet surfaces
Avoid excessive cards, gradients, shadows, and borders.
Group information through spacing, subtle surface changes, and restrained dividers.
Persistent context
Navigation, workspace context, filters, and important status information should remain easy to find.
Users should rarely need to wonder "where am I?"
2. Visual References
Foxglove

Borrow:

Dense technical dashboards
Dark application chrome
Professional engineering-tool aesthetic
Persistent navigation
Data-heavy panels
Subtle borders
Compact controls
Visualization-oriented hierarchy
Strong distinction between application chrome and working canvas

Avoid:

Excessively dark surfaces with no hierarchy
Overly specialized visualization styling when the interface is not displaying data
Discord

Borrow:

Clear application/workspace hierarchy
Persistent sidebar navigation
Strong active/selected states
Compact interaction patterns
Familiar channel/list structures
Contextual menus
Real-time status indicators
Efficient use of horizontal space

Avoid:

Highly saturated branding
Excessively playful styling
Large rounded cards as a default pattern
GitHub

Borrow:

Developer-oriented information architecture
Repository/project hierarchy
Excellent use of typography
Code and technical content presentation
Tables and dense lists
Clear action hierarchy
Familiar form controls
Strong accessibility conventions
Restrained use of borders and shadows

Avoid:

Excessive reliance on white backgrounds
Generic enterprise-dashboard card layouts
3. Brand Personality

The interface should feel:

Attribute	Direction
Technical	High
Professional	High
Friendly	Moderate
Playful	Low
Dense	High
Minimal	Moderate
Expressive	Moderate
Futuristic	Low
Developer-oriented	Very high
Enterprise	Moderate
Visual noise	Very low
Keywords

Precise · Technical · Calm · Dense · Modular · Familiar · Observable · Collaborative · Developer-centric

4. Color System

The color foundation is based on the canonical Solarized palette.

Solarized Base Colors
base03  #002B36
base02  #073642
base01  #586E75
base00  #657B83
base0   #839496
base1   #93A1A1
base2   #EEE8D5
base3   #FDF6E3

yellow  #B58900
orange  #CB4B16
red     #DC322F
magenta #D33682
violet  #6C71C4
blue    #268BD2
cyan    #2AA198
green   #859900

5. Semantic Color Tokens

Do not reference raw Solarized colors directly in components.

Use semantic tokens instead.

Dark Theme
:root {
  --color-bg: #002B36;
  --color-bg-subtle: #073642;
  --color-surface: #073642;
  --color-surface-raised: #0A3B46;
  --color-surface-hover: #104450;
  --color-surface-active: #174D58;

  --color-border: #174D58;
  --color-border-subtle: #103E48;
  --color-border-strong: #586E75;

  --color-text: #93A1A1;
  --color-text-muted: #839496;
  --color-text-subtle: #657B83;
  --color-text-strong: #EEE8D5;
  --color-text-inverse: #002B36;

  --color-primary: #268BD2;
  --color-primary-hover: #2F96DD;
  --color-primary-active: #1E7DBF;

  --color-success: #859900;
  --color-info: #2AA198;
  --color-warning: #B58900;
  --color-danger: #DC322F;

  --color-accent: #6C71C4;
  --color-highlight: #D33682;
}

Light Theme
[data-theme="light"] {
  --color-bg: #FDF6E3;
  --color-bg-subtle: #EEE8D5;
  --color-surface: #FDF6E3;
  --color-surface-raised: #FFFFFF;
  --color-surface-hover: #EEE8D5;
  --color-surface-active: #E5DEC9;

  --color-border: #D6D0BC;
  --color-border-subtle: #E5DFCC;
  --color-border-strong: #93A1A1;

  --color-text: #586E75;
  --color-text-muted: #657B83;
  --color-text-subtle: #839496;
  --color-text-strong: #002B36;
  --color-text-inverse: #FDF6E3;

  --color-primary: #268BD2;
  --color-primary-hover: #1F78B8;
  --color-primary-active: #19689F;

  --color-success: #859900;
  --color-info: #2AA198;
  --color-warning: #B58900;
  --color-danger: #DC322F;

  --color-accent: #6C71C4;
  --color-highlight: #D33682;
}

6. Color Usage Rules
Primary Blue

Use blue for:

Primary actions
Links
Focus indicators
Selected navigation
Active tabs
Interactive data points
Cyan

Use cyan for:

Informational states
Live/connected states
Secondary actions
Telemetry
Real-time indicators
Green

Use green for:

Success
Healthy
Online
Completed
Passing
Yellow

Use yellow for:

Warning
Degraded states
Attention required
Pending operations
Orange

Use orange for:

Elevated warning
Important notices
System events requiring attention
Red

Use red only for:

Errors
Destructive actions
Failed operations
Critical states
Violet

Use violet for:

Secondary categorization
Automation
Integrations
Special tooling
Magenta

Use magenta sparingly for:

Highlights
Special events
Distinctive user-generated content
7. Typography

Typography should combine the readability of GitHub with the technical character of engineering tools.

Font Stack
UI
font-family:
  Inter,
  -apple-system,
  BlinkMacSystemFont,
  "Segoe UI",
  sans-serif;

Code
font-family:
  "JetBrains Mono",
  "SFMono-Regular",
  Consolas,
  "Liberation Mono",
  monospace;


If Inter or JetBrains Mono are unavailable, fall back gracefully.

8. Type Scale
xs       11px / 16px
sm       12px / 18px
base     14px / 20px
md       15px / 22px
lg       16px / 24px
xl       18px / 26px
2xl      20px / 28px
3xl      24px / 32px
4xl      30px / 38px
5xl      36px / 44px

Default Application Text

Use 14px as the primary application size.

This keeps the interface compact without sacrificing readability.

9. Typography Hierarchy
Page Title
24px
font-weight: 600
line-height: 32px

Section Heading
16px
font-weight: 600
line-height: 24px

Body
14px
font-weight: 400
line-height: 20px

Secondary Text
13px
color: --color-text-muted

Labels
12px
font-weight: 500

Metadata
11px
font-family: monospace
color: --color-text-muted

10. Spacing

Use a 4px base unit.

4px    1x
8px    2x
12px   3x
16px   4x
20px   5x
24px   6x
32px   8x
40px   10x
48px   12x
64px   16x

Default Rules
Inline spacing: 8px
Form control gap: 8px
Related content: 12px
Component padding: 12px
Section spacing: 24px
Major layout spacing: 32px

Avoid arbitrary spacing values.

11. Border Radius

The interface should be moderately restrained rather than heavily rounded.

radius-sm:   3px
radius-md:   5px
radius-lg:   7px
radius-xl:   10px
radius-full: 9999px

Usage
Inputs: 5px
Buttons: 5px
Cards/panels: 7px
Badges: 9999px
Dialogs: 10px

Do not use excessive pill-shaped containers.

12. Elevation

Prefer borders over shadows.

Level 0

Flat application background.

No shadow

Level 1

Raised controls and panels.

0 1px 2px rgba(0, 0, 0, 0.20)

Level 2

Dropdowns and popovers.

0 4px 12px rgba(0, 0, 0, 0.30)

Level 3

Dialogs and modal surfaces.

0 12px 32px rgba(0, 0, 0, 0.40)


Shadows should remain subtle.

13. Application Layout

The primary application layout should use a persistent three-zone structure.

┌───────────────────────────────────────────────────────────┐
│                         Top Bar                           │
├──────────┬───────────────────────────────┬───────────────┤
│          │                               │               │
│ Primary  │                               │   Context /   │
│ Sidebar  │       Main Workspace          │   Inspector   │
│          │                               │               │
│          │                               │               │
└──────────┴───────────────────────────────┴───────────────┘

Primary Sidebar

Inspired by Discord:

Workspace selector
Project navigation
Channels/resources
Favorites
Recent items
User/account controls
Main Workspace

Inspired by Foxglove and GitHub:

Tabs
Toolbars
Data views
Editors
Lists
Dashboards
Code
Activity
Context Panel

Optional.

Used for:

Properties
Inspector
Metadata
Details
Filters
Related resources
14. Navigation

Navigation should be persistent and predictable.

Sidebar Width
Collapsed:  56px
Default:    240px
Expanded:   280px


Avoid sidebar widths above 320px.

Navigation Item
Height: 32px
Padding: 0 8px
Radius: 5px
Icon: 16px
Gap: 8px

States
Default
Hover
Active
Selected
Disabled


Active items should use a subtle surface background and primary-color indicator rather than a large saturated block.

Example:

│ ●  Dashboard
│
│   Projects
│   ├─ Core
│   ├─ Mobile
│   └─ Infrastructure

15. Top Bar

The top bar should communicate global context.

Recommended contents:

[Workspace] / [Project] / [View]

                    Search

       Sync Status   Notifications   Avatar

Height
48px


Avoid oversized headers.

16. Command/Search Interface

Search should be a first-class interaction.

Search Trigger
┌──────────────────────────────────────┐
│  ◯  Search...                 ⌘ K    │
└──────────────────────────────────────┘


Use ⌘ K on macOS and Ctrl K elsewhere.

Search Overlay

Should support:

Commands
Projects
Files
Users
Channels
Settings
Recent items

Results should expose keyboard shortcuts where appropriate.

17. Buttons

Buttons should be compact and functional.

Primary
Background: blue
Text: base3


Used for:

Create
Save
Connect
Submit
Confirm
Secondary
Background: surface
Border: border
Text: text

Ghost
Background: transparent


Used for:

Toolbar actions
Navigation
Secondary controls
Danger
Background: red
Text: base3


Only use for destructive operations.

Button Heights
Small: 28px
Default: 32px
Large: 36px

18. Inputs

Inputs should resemble developer tooling rather than consumer forms.

Height: 32px
Padding: 0 8px
Border: 1px
Radius: 5px

Focus

Use a visible Solarized blue focus ring.

box-shadow:
  0 0 0 2px rgba(38, 139, 210, 0.30);


Never remove focus indication.

19. Cards and Panels

Cards should be used sparingly.

Prefer:

Section
──────────────
Content


over:

┌────────────────────┐
│                    │
│      Content       │
│                    │
└────────────────────┘


Use cards when content genuinely needs separation.

Panel
Background: surface
Border: border
Radius: 7px

20. Tables

Tables are a core component.

Inspired primarily by GitHub's data presentation.

Characteristics
Compact row height
Sticky headers where useful
Clear column alignment
Monospace for technical values
Hover state
Keyboard navigation where appropriate
Default Row
Height: 36px

Dense Row
Height: 28px

Header
Font size: 11px
Font weight: 600
Text transform: uppercase
Letter spacing: 0.04em


Do not overuse uppercase in the rest of the interface.

21. Code

Code should feel native to the application.

Code Surface
Background: base02
Font: JetBrains Mono
Font size: 12px
Line height: 20px

Syntax Colors
Keyword:   violet
Function:  blue
String:    cyan
Number:    orange
Comment:   base01
Variable:  base1
Type:      yellow
Error:     red


Keep syntax highlighting restrained.

22. Status Indicators

Status indicators should be immediately recognizable.

● Connected
● Online
● Healthy

● Pending
● Degraded

● Offline
● Failed


Recommended semantic colors:

Success → green
Info    → cyan
Warning → yellow
Error   → red


Do not communicate status through color alone.

Pair color with:

Icon
Label
Tooltip
Accessible text

when appropriate.

23. Badges

Badges communicate metadata rather than actions.

Examples:

PRO
BETA
OPEN
PRIVATE
RUNNING
v2.4.1

Style
Font: 11px
Height: 20px
Padding: 0 6px
Radius: full


Use muted backgrounds.

Avoid highly saturated badges everywhere.

24. Tabs

Tabs should feel like workspace navigation.

┌──────────┬──────────┬──────────┐
│ Overview │ Activity │ Settings │
└──────────┴──────────┴──────────┘


Active tab:

Strong text
Solarized blue indicator
Optional subtle surface background

Inactive tabs:

Muted text
No heavy border
25. Toolbars

Toolbars should prioritize compactness.

[ + ] [ Edit ] [ Filter ] [ Sort ]       [ ⋮ ]


Use icon-only buttons only when the icon is unambiguous.

Tooltips are required for unfamiliar icon-only actions.

26. Icons

Use a consistent 16px icon system.

Recommended sizes:

12px — inline metadata
14px — compact controls
16px — default
20px — prominent controls
24px — navigation/empty states


Icons should generally use a 1.5px–2px stroke.

Avoid mixing filled and outlined icon systems without a deliberate reason.

27. Modals and Dialogs

Dialogs should be reserved for focused tasks.

┌─────────────────────────────────────┐
│ Create Project                    × │
├─────────────────────────────────────┤
│                                     │
│ Name                                │
│ [_______________________________]   │
│                                     │
│ Description                         │
│ [_______________________________]   │
│                                     │
├─────────────────────────────────────┤
│                    Cancel   Create  │
└─────────────────────────────────────┘

Rules
Keep dialogs narrow.
Avoid nested dialogs.
Use clear primary/secondary actions.
Destructive confirmations must clearly describe consequences.
28. Notifications

Notifications should be useful rather than distracting.

Types:

Success
Info
Warning
Error


Use toast notifications for transient feedback.

Use persistent banners for issues requiring attention.

Do not use notifications for every background operation.

29. Empty States

Empty states should be concise and actionable.

No projects yet

Create your first project to get started.

[ Create Project ]


Avoid large illustrations unless the product context calls for them.

30. Loading States

Prefer skeletons for structured content.

████████████████
██████████
████████████████████


Use spinners for short, indeterminate actions.

Use progress bars when progress can be measured.

31. Data Visualization

Visualization should follow the same restrained visual language.

Primary Series
Blue

Secondary Series
Cyan
Green
Violet
Yellow
Orange
Magenta

Critical
Red


Gridlines should use extremely low-contrast Solarized tones.

Avoid pure white gridlines.

32. Real-Time Data

For live systems, make temporal state obvious.

Use:

● LIVE


or:

● Connected


A subtle pulse may be used for live indicators.

Do not continuously animate large portions of the UI.

Animation should communicate change, not decorate the interface.

33. Motion

Motion should be fast and subtle.

Micro interaction: 100–150ms
Standard transition: 150–200ms
Panel transition: 200–250ms
Modal transition: 200–250ms


Recommended easing:

cubic-bezier(0.2, 0.8, 0.2, 1)


Avoid:

Bounce
Excessive spring animation
Large page transitions
Constant decorative movement

Respect:

prefers-reduced-motion

34. Interaction States

Every interactive component should define:

Default
Hover
Focus
Active
Selected
Disabled
Loading
Error


Example:

Default → normal surface
Hover → lighter surface
Focus → blue focus ring
Active → darker/lighter pressed surface
Selected → blue-accented state
Disabled → reduced contrast
Loading → progress indicator
Error → red semantic treatment

35. Accessibility

Accessibility is part of the design system rather than an implementation detail.

Requirements
WCAG AA contrast minimum where applicable
Visible keyboard focus
Keyboard-accessible navigation
Screen-reader labels for icon-only controls
Color must never be the sole status indicator
Respect reduced-motion preferences
Logical tab order
Semantic HTML
Accessible error messaging
Focus

Never use:

outline: none;


without replacing it with an equivalent visible focus state.

36. Responsive Behavior

The application is primarily optimized for desktop.

Breakpoints
Small:   < 768px
Medium:  768–1023px
Large:   1024–1439px
XL:      1440px+

Desktop

Use:

Sidebar + Workspace + Optional Inspector

Tablet

Collapse:

Sidebar → compact
Inspector → overlay/drawer

Mobile

Prioritize:

Main content
Navigation drawer
Contextual actions


Do not attempt to fit the entire desktop workspace into a mobile viewport.

37. Density Modes

The application should support multiple information densities.

Comfortable
Row: 40px
Control: 36px

Default
Row: 36px
Control: 32px

Compact
Row: 28px
Control: 28px


Default should be optimized for developers and technical users.

38. Dark Theme Surface Hierarchy

Use the following hierarchy:

base03
  ↓
Application background

base02
  ↓
Sidebar / panels / code surfaces

Custom raised surface
  ↓
Cards / menus / selected areas

base1 / base0
  ↓
Text

base3
  ↓
High-emphasis text


Do not make every panel a different shade.

Three or four meaningful surface levels are enough.

39. Light Theme Surface Hierarchy
base3
  ↓
Application background

base2
  ↓
Sidebar / secondary surfaces

white
  ↓
Raised content

base00/base01
  ↓
Text

base03
  ↓
High-emphasis text

40. GitHub-Inspired Content Patterns

For developer-facing content, prefer:

Breadcrumbs
Tabs
Tables
Diff views
Code blocks
Activity timelines
Inline metadata
Compact filters
Command menus
Keyboard shortcuts

Example:

project / services / api

Overview   Issues   Activity   Settings

──────────────────────────────────────

Recent Activity

● Deployment completed       2m
● Build #481 passed          8m
● Configuration updated     15m

41. Discord-Inspired Communication Patterns

For collaborative features, use:

Persistent channels
User presence
Threaded conversations
Contextual actions
Mentions
Unread indicators
Recent activity
Compact avatars

Avoid copying Discord's exact visual identity.

The goal is to borrow the interaction model, not reproduce its branding.

42. Foxglove-Inspired Technical Patterns

For technical workspaces, prioritize:

Dockable panels
Resizable panes
Persistent tools
Data inspectors
Time-series views
Status indicators
Technical metadata
Dense controls
Multiple simultaneous information views

Example:

┌──────────┬──────────────────────┬─────────────┐
│          │                      │             │
│ Sources  │     Visualization    │ Inspector   │
│          │                      │             │
│          │                      │             │
├──────────┴──────────────────────┴─────────────┤
│                 Timeline                      │
└───────────────────────────────────────────────┘

43. GitHub + Discord + Foxglove Synthesis

The resulting product should combine:

Foxglove
    ↓
Technical workspace
Dense information
Observability
Docked tools

Discord
    ↓
Persistent context
Navigation
Presence
Collaboration
Real-time interaction

GitHub
    ↓
Developer workflows
Code
Tables
Repositories
Activity
Structured information

Solarized
    ↓
Color language
Calm contrast
Semantic states
Long-session comfort


The result should not look like three products combined.

It should feel like one coherent developer platform.

44. Component Priority

Build the design system in this order:

Tier 1 — Foundation
Colors
Typography
Spacing
Icons
Borders
Radius
Focus states
Tier 2 — Navigation
Sidebar
Top bar
Breadcrumbs
Tabs
Search
Command palette
Tier 3 — Core Controls
Buttons
Inputs
Selects
Checkboxes
Toggles
Menus
Tooltips
Tier 4 — Information
Tables
Lists
Cards
Badges
Status indicators
Activity feeds
Tier 5 — Advanced
Panels
Drawers
Dialogs
Inspectors
Editors
Data visualizations
45. Design Tokens

A conceptual token set:

:root {
  /* Color */
  --color-bg: #002B36;
  --color-surface: #073642;
  --color-surface-raised: #0A3B46;

  --color-border: #174D58;

  --color-text: #93A1A1;
  --color-text-muted: #657B83;
  --color-text-strong: #EEE8D5;

  --color-primary: #268BD2;
  --color-success: #859900;
  --color-info: #2AA198;
  --color-warning: #B58900;
  --color-danger: #DC322F;

  /* Typography */
  --font-ui: Inter, sans-serif;
  --font-mono: "JetBrains Mono", monospace;

  /* Radius */
  --radius-sm: 3px;
  --radius-md: 5px;
  --radius-lg: 7px;
  --radius-xl: 10px;

  /* Spacing */
  --space-1: 4px;
  --space-2: 8px;
  --space-3: 12px;
  --space-4: 16px;
  --space-5: 20px;
  --space-6: 24px;
  --space-8: 32px;

  /* Motion */
  --duration-fast: 120ms;
  --duration-normal: 180ms;
  --duration-slow: 240ms;

  --ease-standard: cubic-bezier(0.2, 0.8, 0.2, 1);
}

46. Do / Don't
Do
Use restrained contrast.
Keep interfaces dense.
Use Solarized colors semantically.
Make technical information easy to scan.
Favor borders and spacing over shadows.
Keep controls compact.
Make keyboard interaction excellent.
Preserve persistent context.
Use monospace typography for technical values.
Make status immediately understandable.
Don't
Use pure black or pure white.
Use gradients as a primary design element.
Overuse rounded cards.
Saturate the entire interface with accent colors.
Use color as the only status indicator.
Hide essential navigation.
Create unnecessary modal dialogs.
Use giant typography in application chrome.
Animate constantly.
Turn every component into a floating card.
47. Example Application

A representative application should look approximately like:

┌───────────────────────────────────────────────────────────────────┐
│  ◆ Workspace / Project / Dashboard       Search       ● Connected │
├──────────────┬───────────────────────────────────────┬────────────┤
│              │                                       │            │
│  OVERVIEW    │  Dashboard                            │ Inspector  │
│              │                                       │            │
│  ◉ Home      │  ┌────────────┐ ┌────────────┐       │ Status     │
│  ◇ Activity  │  │ Services   │ │ Deployments│       │ ────────   │
│              │  │     24     │ │      8     │       │ Healthy    │
│  PROJECTS    │  └────────────┘ └────────────┘       │            │
│              │                                       │ Version    │
│  ▾ Core      │  Recent Activity                     │ 2.8.1      │
│    API       │  ───────────────────────────────      │            │
│    Web       │  ● Deployment completed       2m      │            │
│    Worker    │  ● Build passed                 5m    │            │
│              │  ● Service restarted            9m    │            │
│  ▾ Tools     │                                       │            │
│    Logs      │                                       │            │
│    Metrics   │                                       │            │
│              │                                       │            │
├──────────────┴───────────────────────────────────────┴────────────┤
│  Connected · 24 services · Last update 14:06:42                   │
└───────────────────────────────────────────────────────────────────┘


The visual treatment should remain quiet:

Solarized Dark background
Slightly lighter panels
Blue active states
Green healthy states
Cyan live information
Yellow warnings
Red failures
Muted gray-blue secondary text
Minimal shadows
Compact controls
Clear hierarchy
48. Final Design Direction

The product should feel like a tool that a technical user can leave open for eight hours without visual fatigue.

The design language is:

Foxglove's technical workspace + Discord's persistent collaborative context + GitHub's developer information architecture + Solarized's calm color science.

The interface should communicate competence rather than spectacle.

Dense, but not cramped.
Dark, but not gloomy.
Technical, but not intimidating.
Minimal, but not empty.
Colorful, but not loud.
Powerful, but predictable.
