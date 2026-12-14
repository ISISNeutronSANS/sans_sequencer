Release Notes Guide
This page gives an overview of the Commit release note process.

Like all documentation, release notes are written as markdown files. 

When to add release notes
Release notes are an important part of communicating with users about the new features and bugfixes. This means that any piece of work that impacts on user experience or that has been requested by users will normally require a release note. Examples of the type of work normally requiring notes:

-New GUIs, algorithms, buttons, menus, documentation etc.
-Work that will require users to change their workflow
-Under the hood work that will make a noticeable difference to users e.g. improving loading speed
-Updating user documentation
-Making changes at the request of users.

The following are examples of when release notes are not required:

-refactoring code in a way that does not alter the user experience
-fixing compiler warnings
-adding unit or system tests
-updating developer documentation.

If in doubt check for guidance.

How to add a release note:
During normal development, add a release note to your commit and name it in one of the following ways:

Using the branch name (prefered name)
Using a short issue describtor (to be used if multiple branches stem from the same issue)

How to write a release note
When adding a release note, always start it with - so that it will be formatted as a bullet point in the collated list, e.g. - A new release note.. Release notes are intended for our non-developer scientific users and should be direct, clear and concise. Your note should summarise your work to a non-developer audience without containing lengthy details of the implementation in the code base.

Most release notes are one or two sentences. If your new feature/bugfix requires lengthy explanations for users you probably need to add or update other documentation. You can then summarise the work in the release note and include a link to the documentation you created.

How to phrase a release note
The phrasing of a release note is subjective, but here's our recommendations:

Start with the Algorithm or Interface where the change has occurred.
Use active voice: what is the Algorithm or Interface now doing?