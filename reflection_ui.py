"""소감 작성 버튼과 입력 창(모달)."""
import discord


class ReflectionModal(discord.ui.Modal):
    """여러 줄로 소감을 쓰고 '제출'을 누르면 한 번에 전달되는 입력 창."""

    def __init__(self, lecture_id: int, lecture_title: str):
        super().__init__(title=f"{lecture_title} 소감"[:45])  # 디스코드 제한: 제목 45자
        self.lecture_id = lecture_id
        self.content = discord.ui.TextInput(
            label="강연 소감",
            style=discord.TextStyle.paragraph,  # 여러 줄 입력
            placeholder="강연에 대한 소감을 자유롭게 적어 주세요.",
            min_length=10,
            max_length=1500,
        )
        self.add_item(self.content)

    async def on_submit(self, interaction: discord.Interaction):
        notifier = interaction.client.notifier
        delivered = await notifier.submit_reflection(interaction.user.id, self.lecture_id, self.content.value)
        if not delivered:
            await interaction.response.send_message("이미 제출했거나 요청이 없는 소감입니다.")
            return

        await interaction.response.send_message("참여해주셔서 감사합니다!")
        if interaction.message:  # 다시 누르지 못하게 버튼을 없앤다
            await interaction.message.edit(view=None)


class WriteReflectionButton(discord.ui.DynamicItem[discord.ui.Button],
                            template=r"reflection:(?P<lecture_id>\d+)"):
    """'소감 작성하기' 버튼. 봇을 재시작해도 눌리도록 강의 ID를 버튼 ID에 담는다."""

    def __init__(self, lecture_id: int):
        super().__init__(discord.ui.Button(
            label="소감 작성하기",
            emoji="📝",
            style=discord.ButtonStyle.primary,
            custom_id=f"reflection:{lecture_id}",
        ))
        self.lecture_id = lecture_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["lecture_id"]))

    async def callback(self, interaction: discord.Interaction):
        request = interaction.client.notifier.find_pending(interaction.user.id, self.lecture_id)
        if request is None:
            await interaction.response.send_message("이미 제출했거나 요청이 없는 소감이에요.")
            return
        await interaction.response.send_modal(ReflectionModal(self.lecture_id, request["title"]))


def reflection_view(lecture_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(WriteReflectionButton(lecture_id))
    return view
