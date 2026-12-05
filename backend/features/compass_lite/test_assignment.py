import asyncio
from collections import Counter

import pytest
from pydantic import ValidationError

from app.conversations.types import CompassExperience
from features.compass_lite.assignment import CompassExperienceAssigner, CompassLiteConfig


class TestCompassExperienceAssigner:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_lite_share, given_block_size", [(0.5, 4), (0.25, 4), (0.5, 2)])
    async def test_every_block_has_the_configured_split(self, in_memory_application_database, given_lite_share: float,
                                                        given_block_size: int):
        # GIVEN an assigner
        given_db = await in_memory_application_database
        given_config = CompassLiteConfig(lite_share=given_lite_share, block_size=given_block_size)
        assigner = CompassExperienceAssigner(given_db, given_config)
        given_blocks = 5

        # WHEN enough users for a few blocks are drawn one by one
        arms = [await assigner.draw() for _ in range(given_blocks * given_block_size)]

        # THEN every block has exactly the configured number of lite users
        expected_lite = round(given_block_size * given_lite_share)
        for start in range(0, len(arms), given_block_size):
            block = Counter(arms[start:start + given_block_size])
            assert block[CompassExperience.LITE] == expected_lite
            assert block[CompassExperience.CLASSIC] == given_block_size - expected_lite

    @pytest.mark.asyncio
    async def test_concurrent_draws_keep_the_split(self, in_memory_application_database):
        # GIVEN an assigner with an even split
        given_db = await in_memory_application_database
        given_config = CompassLiteConfig(lite_share=0.5, block_size=4)
        assigner = CompassExperienceAssigner(given_db, given_config)

        # WHEN many users are drawn at the same time
        arms = await asyncio.gather(*[assigner.draw() for _ in range(40)])

        # THEN the split stays (nearly) even: concurrent refills can at most add a partial block
        counts = Counter(arms)
        assert abs(counts[CompassExperience.LITE] - counts[CompassExperience.CLASSIC]) <= given_config.block_size


class TestCompassLiteConfig:
    def test_rejects_a_share_that_does_not_fit_the_block(self):
        # GIVEN a share that is not a whole number of users per block
        # WHEN the config is created
        # THEN it is rejected
        with pytest.raises(ValidationError):
            CompassLiteConfig(lite_share=0.5, block_size=3)
