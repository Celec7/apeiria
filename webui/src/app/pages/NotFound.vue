<script setup lang="ts">
import { Heading } from "@/components/yam3x/heading";
import { Button } from "@/components/yam3x/button";
</script>
<template>
  <section class="content-flow">
    <Heading :level="2" variant="headline" size="small">页面未找到</Heading>
    <p class="type-body-large">请检查地址，或返回运行概览。</p>
    <div>
      <Button href="#/run/overview" variant="outlined">返回概览</Button>
    </div>
  </section>
</template>
