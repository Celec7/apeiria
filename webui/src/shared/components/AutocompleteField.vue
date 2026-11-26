<script setup lang="ts">
import {
  Autocomplete,
  type AutocompleteOption,
} from "@/components/yam3x/autocomplete";

defineProps<{
  label: string;
  name: string;
  options: AutocompleteOption[];
  maxlength: number;
  disabled?: boolean;
}>();
const value = defineModel<string>({ required: true });
</script>

<template>
  <Autocomplete
    v-model="value"
    :label="label"
    :name="name"
    :options="options"
    :virtual="options.length > 50"
    float-label="always"
    hide-no-data
    :disabled="disabled"
  >
    <template #input="{ inputProps }">
      <input
        v-bind="inputProps"
        class="yam3x-autocomplete__input"
        autocapitalize="none"
        spellcheck="false"
        :maxlength="maxlength"
      />
    </template>
  </Autocomplete>
</template>
